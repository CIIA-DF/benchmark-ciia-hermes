"""Calcula os 7 indicadores do bloco O a partir de uma exportação JSONL v2 (somente leitura).

Uso: `python -m scripts.indicators EXPORT.jsonl [--by executor|task]`.

Lê apenas o arquivo gerado por `scripts.export_chat` (stdlib; não acessa banco nem rede) e imprime
um JSON em stdout. Cada indicador traz `value`, `numerator`, `denominator`, `unit` e `gaps`
(contagem por motivo). Dado ausente nunca vira zero: denominador 0 ou sem fonte dá `value: null`
com `null_reason`. Linha com `export_version` diferente de "2" é recusada (código 1).
Definições, fontes e limitações: docs/04-operacoes/indicadores.md.
"""

import argparse
import json
import math
import statistics
import sys
from collections import Counter
from pathlib import Path

EXPECTED_VERSION = "2"
WRITE_TOOLS = ("registrar_pendencia", "salvar_minuta")
TERMINAL = ("succeeded", "failed", "timed_out")
ACTIVE = ("queued", "running")


class ExportError(ValueError):
    """Arquivo ilegível, JSON inválido ou versão de exportação não suportada."""


def load_runs(lines):
    """Converte linhas JSONL em runs; recusa qualquer `export_version` diferente de "2"."""
    runs = []
    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except json.JSONDecodeError as error:
            raise ExportError(f"linha {number}: JSON inválido.") from error
        if not isinstance(item, dict) or item.get("export_version") != EXPECTED_VERSION:
            found = item.get("export_version") if isinstance(item, dict) else None
            raise ExportError(
                f"linha {number}: export_version {found!r} não suportada; "
                f"este script lê somente a versão {EXPECTED_VERSION!r}."
            )
        runs.append(item)
    return runs


def ratio(numerator, denominator):
    return numerator / denominator if denominator else None


def indicator(unit, numerator, denominator, gaps, null_reason=None, **extra):
    """Monta o bloco padrão; `value` é nulo com motivo quando não há denominador."""
    value = ratio(numerator, denominator)
    block = {
        "value": value,
        "numerator": numerator,
        "denominator": denominator,
        "unit": unit,
        "gaps": gaps,
    }
    if value is None:
        block["null_reason"] = null_reason or "denominador zero"
    block.update(extra)
    return block


def is_success(attempt):
    status = attempt.get("http_status")
    return status is not None and 200 <= status < 300


def is_error(attempt):
    status = attempt.get("http_status")
    return attempt.get("response_state") == "interrupted" or (status is not None and status >= 400)


def has_outcome(attempt):
    return attempt.get("http_status") is not None or attempt.get("response_state") == "interrupted"


def logical_view(run):
    """Associa cada chamada lógica às suas tentativas (ordem de início) pelo `tool_call_id`."""
    observed = run["observed"]
    attempts = {}
    orphans = 0
    known = {call["tool_call_id"] for call in observed["logical_calls"]}
    ordered = sorted(
        enumerate(observed["physical_attempts"]),
        key=lambda pair: (pair[1].get("started_at") or 0.0, pair[0]),
    )
    for _, attempt in ordered:
        if attempt.get("tool_call_id") in known:
            attempts.setdefault(attempt["tool_call_id"], []).append(attempt)
        else:
            orphans += 1
    return [(call, attempts.get(call["tool_call_id"], [])) for call in observed["logical_calls"]], (
        orphans
    )


def classify(attempts):
    """success: algum 2xx; indeterminate: sem 2xx e alguma tentativa sem desfecho; senão failure."""
    if not attempts:
        return "no_attempts"
    if any(is_success(a) for a in attempts):
        return "success"
    if any(not has_outcome(a) for a in attempts):
        return "indeterminate"
    return "failure"


def logical_success(runs):
    counts = Counter()
    orphans = 0
    for run in runs:
        pairs, extra = logical_view(run)
        orphans += extra
        counts.update(classify(attempts) for _, attempts in pairs)
    denominator = counts["success"] + counts["failure"]
    gaps = {
        "chamadas_sem_tentativa_fisica": counts["no_attempts"],
        "chamadas_sem_desfecho_conhecido": counts["indeterminate"],
        "tentativas_sem_chamada_logica": orphans,
    }
    return indicator(
        "fração de chamadas lógicas",
        counts["success"],
        denominator,
        gaps,
        "sem chamadas avaliáveis",
    )


def attempt_error(runs):
    errors = known = unknown = 0
    for run in runs:
        for attempt in run["observed"]["physical_attempts"]:
            if not has_outcome(attempt):
                unknown += 1
                continue
            known += 1
            errors += is_error(attempt)
    return indicator(
        "fração de tentativas físicas",
        errors,
        known,
        {"tentativas_sem_desfecho": unknown},
        "sem tentativas com desfecho conhecido",
    )


def retry_recovery(runs):
    failed_calls = recovered = unknown_calls = new_attempt = 0
    for run in runs:
        for _, attempts in logical_view(run)[0]:
            if not any(has_outcome(a) and is_error(a) for a in attempts):
                continue
            failed_calls += 1
            failed_before = retried = False
            for attempt in attempts:  # já em ordem de início
                retried = retried or failed_before
                if is_success(attempt) and failed_before:
                    recovered += 1
                    break
                failed_before = failed_before or (has_outcome(attempt) and is_error(attempt))
            new_attempt += retried
            unknown_calls += any(not has_outcome(a) for a in attempts)
    return indicator(
        "fração de chamadas lógicas com falha",
        recovered,
        failed_calls,
        {"chamadas_com_tentativa_sem_desfecho": unknown_calls},
        "nenhuma chamada com tentativa falha",
        calls_with_new_attempt=new_attempt,
    )


def effect_phases(attempt):
    return [p for p in attempt.get("phases", []) if p.get("phase") == "effect_confirmed"]


def confirmed_effect(runs):
    confirmed = total = no_attempts = indeterminate = 0
    original = replay_only = replay_phases = missing_artifact = 0
    for run in runs:
        stored = {a["artifact_id"] for a in run["observed"]["artifacts"]}
        for call, attempts in logical_view(run)[0]:
            if call["tool"] not in WRITE_TOOLS:
                continue
            phases = [p for a in attempts for p in effect_phases(a)]
            if not attempts:
                no_attempts += 1
                continue
            if not phases and any(not has_outcome(a) for a in attempts):
                indeterminate += 1
                continue
            total += 1
            if phases:
                confirmed += 1
                if any(p.get("replayed") is False for p in phases):
                    original += 1
                elif all(p.get("replayed") for p in phases):
                    replay_only += 1
            replay_phases += sum(1 for p in phases if p.get("replayed"))
            missing_artifact += sum(
                1 for p in phases if p.get("artifact_id") and p["artifact_id"] not in stored
            )
    return indicator(
        "fração de chamadas lógicas de escrita",
        confirmed,
        total,
        {
            "escritas_sem_tentativa_fisica": no_attempts,
            "escritas_sem_desfecho_conhecido": indeterminate,
            "fases_com_artefato_fora_da_exportacao": missing_artifact,
        },
        "sem chamadas de escrita avaliáveis",
        confirmed_with_original_effect=original,
        confirmed_only_by_replay=replay_only,
        replay_phases=replay_phases,
    )


def finished_runs(runs):
    counts = Counter()
    not_started = finished_without_start = 0
    for run in runs:
        observed = run["observed"]
        status = observed["status"]
        if observed.get("started_at") is None:
            not_started += status in ACTIVE
            finished_without_start += status in TERMINAL
            continue
        counts[status if status in TERMINAL + ACTIVE else "outros"] += 1
    started = sum(counts.values())
    closed = sum(counts[s] for s in TERMINAL)
    distribution = {s: counts[s] for s in (*TERMINAL, *ACTIVE, "outros")}
    return indicator(
        "fração de runs iniciados",
        closed,
        started,
        {
            "runs_ativos_sem_inicio": not_started,
            "runs_encerrados_sem_inicio": finished_without_start,
            "runs_com_status_desconhecido": counts["outros"],
        },
        "nenhum run iniciado",
        distribution=distribution,
    )


def percentile(sorted_values, fraction):
    """Posto mais próximo (nearest-rank): menor valor com ao menos `fraction` das amostras."""
    return sorted_values[max(math.ceil(fraction * len(sorted_values)) - 1, 0)]


def iterations(runs):
    sample = []
    active = legacy = 0
    for run in runs:
        observed = run["observed"]
        if observed["status"] not in TERMINAL:
            active += 1
        elif observed["legacy_tool_stages"] and not observed["logical_calls"]:
            legacy += 1
        else:
            sample.append(len(observed["logical_calls"]))
    sample.sort()
    gaps = {"runs_ativos_excluidos": active, "runs_legados_sem_chamada_logica": legacy}
    if not sample:
        return indicator("chamadas lógicas por run", 0, 0, gaps, "nenhum run encerrado avaliável")
    return {
        "value": {"median": statistics.median(sample), "p95": percentile(sample, 0.95)},
        "numerator": sum(sample),
        "denominator": len(sample),
        "unit": "chamadas lógicas por run (mediana e p95 por posto mais próximo)",
        "gaps": gaps,
    }


def unobserved_calls(runs):
    unobserved = declared = 0
    gaps = Counter(
        sem_conteudo=0, sem_experimento_declarado=0, parametro_ausente=0, parametro_invalido=0
    )
    for run in runs:
        content, experiment = run.get("content"), run["declared"]["experiment"]
        if content is None:
            gaps["sem_conteudo"] += 1
        elif experiment is None:
            gaps["sem_experimento_declarado"] += 1
        else:
            parameters = content.get("parameters")
            value = (
                parameters.get("unobserved_tool_calls") if isinstance(parameters, dict) else None
            )
            if value is None:
                gaps["parametro_ausente"] += 1
            elif isinstance(value, bool) or not isinstance(value, int) or value < 0:
                gaps["parametro_invalido"] += 1
            else:
                unobserved += value
                declared += len(experiment.get("tool_calls") or [])
    reason = "export sem --include-content" if runs and gaps["sem_conteudo"] == len(runs) else None
    return indicator(
        "fração de chamadas tentadas pelo agente",
        unobserved,
        unobserved + declared,
        dict(gaps),
        reason or "sem runs com contagem declarada",
    )


def compute(runs):
    return {
        "runs": len(runs),
        "logical_success": logical_success(runs),
        "attempt_error": attempt_error(runs),
        "retry_recovery": retry_recovery(runs),
        "confirmed_effect": confirmed_effect(runs),
        "finished_runs": finished_runs(runs),
        "iterations": iterations(runs),
        "unobserved_calls": unobserved_calls(runs),
    }


def group_key(run, by):
    if by == "executor":
        return run.get("executor") or "(sem_executor)"
    return (run["observed"].get("task_metadata") or {}).get("task_id") or "(sem_task_id)"


def report(runs, by=None):
    result = {"export_version": EXPECTED_VERSION, **compute(runs)}
    if by:
        groups = {}
        for run in runs:
            groups.setdefault(group_key(run, by), []).append(run)
        result["by"] = by
        result["groups"] = {key: compute(groups[key]) for key in sorted(groups)}
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("export", type=Path, help="arquivo JSONL v2 de scripts.export_chat")
    parser.add_argument("--by", choices=("executor", "task"), help="agrupa por executor ou task_id")
    args = parser.parse_args(argv)
    try:
        with args.export.open(encoding="utf-8") as source:
            runs = load_runs(source)
        output = report(runs, args.by)
    except (ExportError, OSError, KeyError, TypeError, AttributeError, UnicodeDecodeError) as error:
        detail = error if isinstance(error, (ExportError, OSError)) else "estrutura inesperada"
        if hasattr(sys.stderr, "reconfigure"):
            sys.stderr.reconfigure(encoding="utf-8")
        print(f"Erro: {detail}", file=sys.stderr)
        return 1
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # JSON com acentos, mesmo em console cp1252
    sys.stdout.write(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
