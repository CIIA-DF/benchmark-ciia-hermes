"""O: indicadores calculados sobre linhas JSONL v2 sintéticas (sem banco)."""

import json
from itertools import count

import pytest

from scripts import indicators

_ids = count(1)


def attempt(call, status, started, phases=(), state=None):
    n = next(_ids)
    return {
        "attempt_id": f"00000000-0000-0000-0000-{n:012d}",
        "tool": "consultar_processo",
        "method": "POST",
        "run_id": "r",
        "tool_call_id": call,
        "started_at": float(started),
        "finished_at": None if status is None and state != "interrupted" else started + 0.1,
        "response_state": state or ("started" if status is None else "prepared"),
        "http_status": status,
        "code": None,
        "client_received": None,
        "phases": [
            {"phase": p, "recorded_at": 0.0, "artifact_id": a, "replayed": r} for p, a, r in phases
        ],
    }


def effect(artifact="a1", replayed=False):
    return ("effect_confirmed", artifact, replayed)


def run(
    calls=(),
    attempts=(),
    status="succeeded",
    executor="hermes",
    task="T1",
    started=1.0,
    artifacts=(),
    legacy=(),
    content=None,
    experiment=None,
):
    item = {
        "export_version": "2",
        "run_id": "r",
        "executor": executor,
        "declared": {"experiment": experiment},
        "observed": {
            "status": status,
            "started_at": started,
            "task_metadata": {"task_id": task},
            "logical_calls": [{"tool_call_id": c, "tool": t} for c, t in calls],
            "physical_attempts": list(attempts),
            "legacy_tool_stages": list(legacy),
            "artifacts": [{"artifact_id": a} for a in artifacts],
        },
    }
    if content is not None:
        item["content"] = content
    return item


READ, PENDING, DRAFT = "consultar_processo", "registrar_pendencia", "salvar_minuta"


def test_retry_recovered_failure_unrecovered_and_timeout():
    recovered = run(
        calls=[("c1", READ)],
        attempts=[attempt("c1", 503, 1), attempt("c1", 200, 2)],
    )
    unrecovered = run(calls=[("c2", READ)], attempts=[attempt("c2", 404, 1), attempt("c2", 404, 2)])
    timeout = run(
        calls=[("c3", READ)],
        attempts=[attempt("c3", None, 1, state="interrupted")],
        status="timed_out",
    )
    result = indicators.compute([recovered, unrecovered, timeout])
    assert result["logical_success"]["numerator"] == 1
    assert result["logical_success"]["denominator"] == 3
    assert result["attempt_error"]["numerator"] == 4
    assert result["attempt_error"]["denominator"] == 5
    assert result["retry_recovery"]["numerator"] == 1
    assert result["retry_recovery"]["denominator"] == 3
    assert result["retry_recovery"]["value"] == pytest.approx(1 / 3)
    assert result["finished_runs"]["distribution"]["timed_out"] == 1


def test_success_before_failure_is_not_recovery():
    item = run(calls=[("c", READ)], attempts=[attempt("c", 200, 1), attempt("c", 500, 2)])
    result = indicators.retry_recovery([item])
    assert (result["numerator"], result["denominator"]) == (0, 1)


def test_attempt_without_outcome_is_gap_not_failure():
    item = run(calls=[("c", READ)], attempts=[attempt("c", None, 1)])
    result = indicators.compute([item])
    assert result["attempt_error"]["value"] is None
    assert result["attempt_error"]["gaps"]["tentativas_sem_desfecho"] == 1
    assert result["logical_success"]["value"] is None
    assert result["logical_success"]["gaps"]["chamadas_sem_desfecho_conhecido"] == 1


def test_active_run_counts_in_distribution_not_as_closed():
    runs = [
        run(status="running"),
        run(status="succeeded"),
        run(status="queued", started=None),
        run(status="timed_out", started=None),
    ]
    result = indicators.finished_runs(runs)
    assert (result["numerator"], result["denominator"]) == (1, 2)
    assert result["distribution"]["running"] == 1
    assert result["gaps"]["runs_ativos_sem_inicio"] == 1
    assert result["gaps"]["runs_encerrados_sem_inicio"] == 1


def test_write_effect_replay_and_artifact_link():
    first = run(
        calls=[("w1", PENDING), ("w2", DRAFT), ("w3", DRAFT), ("rd", READ)],
        attempts=[
            attempt("w1", 503, 1),
            attempt("w1", 200, 2, [("started", None, None), effect("a1", False)]),
            attempt("w2", 200, 3, [effect("a2", True)]),  # só replay
            attempt("w3", 409, 4),  # recusada: sem efeito
            attempt("rd", 200, 5),
        ],
        artifacts=["a1"],  # a2 fora da exportação
    )
    result = indicators.confirmed_effect([first])
    assert (result["numerator"], result["denominator"]) == (2, 3)
    assert result["confirmed_with_original_effect"] == 1
    assert result["confirmed_only_by_replay"] == 1
    assert result["replay_phases"] == 1
    assert result["gaps"]["fases_com_artefato_fora_da_exportacao"] == 1


def test_legacy_run_without_physical_attempts_is_gap():
    legacy = run(
        calls=[("c", READ), ("w", PENDING)],
        legacy=[{"tool_call_id": "c", "attempt": 1}],
    )
    result = indicators.compute([legacy])
    assert result["logical_success"]["value"] is None
    assert result["logical_success"]["gaps"]["chamadas_sem_tentativa_fisica"] == 2
    assert result["confirmed_effect"]["value"] is None
    assert result["confirmed_effect"]["gaps"]["escritas_sem_tentativa_fisica"] == 1
    stages_only = run(legacy=[{"tool_call_id": "c", "attempt": 1}])
    assert indicators.iterations([stages_only])["value"] is None
    assert indicators.iterations([stages_only])["gaps"]["runs_legados_sem_chamada_logica"] == 1


def test_iterations_median_and_p95_exclude_active_runs():
    sizes = [1, 2, 3, 4, 100]
    runs = [run(calls=[(f"c{i}", READ) for i in range(n)]) for n in sizes]
    runs.append(run(calls=[("x", READ)], status="running"))
    result = indicators.iterations(runs)
    assert result["value"] == {"median": 3, "p95": 100}
    assert result["numerator"] == sum(sizes) and result["denominator"] == 5
    assert result["gaps"]["runs_ativos_excluidos"] == 1
    # run encerrado sem nenhuma chamada é zero real, não lacuna
    assert indicators.iterations([run()])["value"] == {"median": 0, "p95": 0}


def test_unobserved_null_without_content_and_computed_with_it():
    runs = [run(), run()]
    result = indicators.unobserved_calls(runs)
    assert result["value"] is None
    assert result["null_reason"] == "export sem --include-content"
    assert result["gaps"]["sem_conteudo"] == 2
    experiment = {"tool_calls": [{}, {}, {}]}
    with_content = [
        run(content={"parameters": {"unobserved_tool_calls": 1}}, experiment=experiment),
        run(content={"parameters": {}}, experiment=experiment),
        run(content={"parameters": {"unobserved_tool_calls": "x"}}, experiment=experiment),
        run(content={"parameters": {}}, experiment=None),
    ]
    result = indicators.unobserved_calls(with_content)
    assert (result["numerator"], result["denominator"]) == (1, 4)
    assert result["gaps"]["parametro_ausente"] == 1
    assert result["gaps"]["parametro_invalido"] == 1
    assert result["gaps"]["sem_experimento_declarado"] == 1
    zero = indicators.unobserved_calls(
        [run(content={"parameters": {"unobserved_tool_calls": 0}}, experiment={"tool_calls": []})]
    )
    assert zero["value"] is None  # denominador 0 não vira 0


def test_zero_denominator_is_null_never_zero():
    result = indicators.compute([])
    for name in ("logical_success", "attempt_error", "retry_recovery", "confirmed_effect"):
        assert result[name]["value"] is None
        assert result[name]["null_reason"]
    assert result["finished_runs"]["value"] is None
    assert result["iterations"]["value"] is None
    # numerador 0 com denominador positivo é zero legítimo
    item = run(calls=[("c", READ)], attempts=[attempt("c", 500, 1)])
    assert indicators.compute([item])["logical_success"]["value"] == 0


def test_wrong_export_version_and_bad_json_rejected():
    good = json.dumps(run())
    with pytest.raises(indicators.ExportError, match="linha 2.*'1'"):
        indicators.load_runs([good, json.dumps({**run(), "export_version": "1"})])
    with pytest.raises(indicators.ExportError, match="linha 1"):
        indicators.load_runs([json.dumps({"run_id": "x"})])
    with pytest.raises(indicators.ExportError, match="JSON inválido"):
        indicators.load_runs(["{"])
    assert len(indicators.load_runs([good, "", "\n", good])) == 2


def test_by_executor_and_task(tmp_path, capsys):
    runs = [
        run(executor="hermes", task="T1", calls=[("c", READ)], attempts=[attempt("c", 200, 1)]),
        run(executor="langgraph", task="T1", calls=[("c", READ)], attempts=[attempt("c", 500, 1)]),
        run(executor="langgraph", task="T2", calls=[("c", READ)], attempts=[attempt("c", 200, 1)]),
    ]
    by_executor = indicators.report(runs, "executor")
    assert set(by_executor["groups"]) == {"hermes", "langgraph"}
    assert by_executor["groups"]["langgraph"]["logical_success"]["value"] == 0.5
    by_task = indicators.report(runs, "task")
    assert by_task["groups"]["T1"]["runs"] == 2 and by_task["groups"]["T2"]["runs"] == 1
    assert "groups" not in indicators.report(runs)

    path = tmp_path / "export.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in runs) + "\n", encoding="utf-8")
    assert indicators.main([str(path), "--by", "task"]) == 0
    printed = json.loads(capsys.readouterr().out)
    assert printed["by"] == "task" and printed["runs"] == 3

    path.write_text(json.dumps({**runs[0], "export_version": "1"}) + "\n", encoding="utf-8")
    assert indicators.main([str(path)]) == 1
    assert "export_version" in capsys.readouterr().err
    assert indicators.main([str(tmp_path / "ausente.jsonl")]) == 1


def test_orphan_attempt_counts_in_attempt_error_not_logical_success():
    item = run(calls=[("c", READ)], attempts=[attempt("c", 200, 1), attempt("x", 500, 2)])
    result = indicators.compute([item])
    assert result["logical_success"]["gaps"]["tentativas_sem_chamada_logica"] == 1
    assert (result["attempt_error"]["numerator"], result["attempt_error"]["denominator"]) == (1, 2)


def test_write_without_known_outcome_is_gap_not_denominator():
    item = run(calls=[("w", DRAFT)], attempts=[attempt("w", None, 1)])
    result = indicators.confirmed_effect([item])
    assert result["gaps"]["escritas_sem_desfecho_conhecido"] == 1
    assert result["denominator"] == 0 and result["value"] is None


def test_retry_unknown_attempt_gap_and_ordering():
    unknown_after = run(calls=[("c", READ)], attempts=[attempt("c", 500, 1), attempt("c", None, 2)])
    result = indicators.retry_recovery([unknown_after])
    assert result["gaps"]["chamadas_com_tentativa_sem_desfecho"] == 1
    assert (result["numerator"], result["denominator"]) == (0, 1)
    # um 2xx depois de tentativa sem desfecho, mas sem erro anterior, não é recuperação
    no_prior_error = run(
        calls=[("c", READ)],
        attempts=[attempt("c", None, 1), attempt("c", 200, 2), attempt("c", 500, 3)],
    )
    result = indicators.retry_recovery([no_prior_error])
    assert (result["numerator"], result["denominator"]) == (0, 1)


def test_new_attempt_counter_separates_unrepeated_failures():
    single = run(calls=[("a", READ)], attempts=[attempt("a", 404, 1)])
    repeated = run(calls=[("b", READ)], attempts=[attempt("b", 404, 1), attempt("b", 404, 2)])
    recovered = run(calls=[("c", READ)], attempts=[attempt("c", 503, 1), attempt("c", 200, 2)])
    for item, expected in ((single, 0), (repeated, 1), (recovered, 1)):
        assert indicators.retry_recovery([item])["calls_with_new_attempt"] == expected
    both = indicators.retry_recovery([single, repeated, recovered])
    assert (both["numerator"], both["denominator"], both["calls_with_new_attempt"]) == (1, 3, 2)


@pytest.mark.parametrize(
    ("status", "error", "success", "known"),
    [
        (399, False, False, True),
        (400, True, False, True),
        (299, False, True, True),
        (300, False, False, True),
        (None, False, False, False),
    ],
)
def test_http_status_boundaries(status, error, success, known):
    probe = attempt("c", status, 1)
    assert (
        indicators.is_error(probe),
        indicators.is_success(probe),
        indicators.has_outcome(probe),
    ) == (error, success, known)


def test_unobserved_invalid_values_and_zero_with_declared_calls():
    experiment = {"tool_calls": [{}, {}]}
    invalid = [
        run(content={"parameters": {"unobserved_tool_calls": value}}, experiment=experiment)
        for value in (True, -1, 1.5)
    ]
    result = indicators.unobserved_calls(invalid)
    assert result["gaps"]["parametro_invalido"] == 3 and result["denominator"] == 0
    zero = indicators.unobserved_calls(
        [run(content={"parameters": {"unobserved_tool_calls": 0}}, experiment=experiment)]
    )
    assert zero["value"] == 0 and (zero["numerator"], zero["denominator"]) == (0, 2)
    unit_minus = indicators.unobserved_calls(
        [run(content={"parameters": {"unobserved_tool_calls": 0}}, experiment=experiment)] * 1
        + [run(content={"parameters": {"unobserved_tool_calls": -1}}, experiment=experiment)]
    )
    assert unit_minus["gaps"]["parametro_invalido"] == 1


def test_cli_rejects_non_utf8_and_malformed_structure(tmp_path, capsys):
    binary = tmp_path / "bin.jsonl"
    binary.write_bytes(b"\xff\xfe\x00\x80\n")
    assert indicators.main([str(binary)]) == 1
    malformed = tmp_path / "bad.jsonl"
    line = run(calls=[("c", READ)], attempts=["texto"])
    malformed.write_text(json.dumps(line) + "\n", encoding="utf-8")
    assert indicators.main([str(malformed)]) == 1
    assert "Erro" in capsys.readouterr().err
