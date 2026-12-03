import json
import sys
from datetime import UTC, datetime
from uuid import UUID

import pytest

from contracts.models import ExperimentRun, ToolCallRecord, ToolContext
from evaluation.metrics import (
    COMPOSITE_PROFILES,
    compute_composite_score,
    generate_preliminary_report,
    load_runs,
    paired_comparison,
    save_preliminary_report,
    summarize,
    summarize_by_difficulty,
    summarize_by_executor,
)
from evaluation.rubric import (
    TextQualityScore,
    compute_blind_agreement,
    evaluate_rubric,
    prepare_blind_packet,
)
from evaluation.runner import (
    ROOT,
    SimulationAdapter,
    build_tool_context,
    execute_adapter_run,
    load_tasks,
    resolve_adapter,
    resolve_cache_mode,
    run_paired_adapters,
    run_simulation,
    verify_freeze_manifest,
)
from evaluation.runner import (
    main as runner_main,
)


def _make_run(
    task_id: str = "DEV-001",
    executor: str = "hermes",
    repetition: int = 1,
    latency_ms: float = 100.0,
    cost_usd: float | None = 0.02,
    verified_success: bool | None = True,
    tool_calls: list[ToolCallRecord] | None = None,
    persisted_artifact_ids: list[str] | None = None,
) -> ExperimentRun:
    ctx = build_tool_context(
        {
            "process_id": "PROC-DEMO-001",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
        }
    )
    return ExperimentRun(
        **ctx.model_dump(),
        task_id=task_id,
        split="development",
        executor=executor,
        repetition=repetition,
        code_commit="abc123",
        harness_version="0.1.0",
        adapter_version="0.1.0",
        model="test-model",
        endpoint_id="local",
        prompt_sha256="0" * 64,
        parameters={},
        started_at=datetime.now(UTC),
        latency_ms=latency_ms,
        tool_calls=tool_calls or [],
        input_tokens=100,
        output_tokens=50,
        cost_usd=cost_usd,
        agent_declared_success=True,
        persisted_artifact_ids=persisted_artifact_ids or [],
        verified_success=verified_success,
        evaluator="EVAL-01" if verified_success is not None else None,
    )


def test_runner_writes_valid_simulated_records(tmp_path, monkeypatch):
    task = {
        "task_id": "DEV-001",
        "split": "development",
        "corpus_version": "synthetic-v1",
        "requirements_version": "demo-v1",
        "process_id": "PROC-DEMO-001",
        "prompt": "Consultar a previsão.",
    }
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(json.dumps([task]), encoding="utf-8")
    monkeypatch.setattr("evaluation.runner.TASKS_PATH", tasks_path)
    monkeypatch.setattr("evaluation.runner.repository_state", lambda: ("abc123", True))

    result_paths = run_simulation("development", 2, tmp_path / "results")

    assert len(result_paths) == 2
    records = [
        ExperimentRun.model_validate_json(path.read_text(encoding="utf-8")) for path in result_paths
    ]
    assert len({record.run_id for record in records}) == 2
    assert all(record.executor == "simulation" for record in records)
    assert all(record.verified_success is None for record in records)
    assert all(record.agent_declared_success is False for record in records)
    assert all(record.parameters["working_tree_dirty"] is True for record in records)
    assert all(isinstance(UUID(path.stem), UUID) for path in result_paths)


def test_runner_rejects_split_without_tasks(tmp_path):
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="Nenhuma tarefa"):
        load_tasks(tasks_path, "final")


def test_metrics_keep_unverified_success_and_missing_cost_unknown(tmp_path, monkeypatch):
    task = {
        "task_id": "DEV-001",
        "split": "development",
        "corpus_version": "synthetic-v1",
        "requirements_version": "demo-v1",
        "process_id": "PROC-DEMO-001",
        "prompt": "Consultar a previsão.",
    }
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(json.dumps([task]), encoding="utf-8")
    from evaluation import runner

    monkeypatch.setattr(runner, "TASKS_PATH", tasks_path)
    monkeypatch.setattr(runner, "repository_state", lambda: ("abc123", False))
    results_dir = tmp_path / "results"
    run_simulation("development", 1, results_dir)

    report = summarize(load_runs(results_dir))

    assert report["run_count"] == 1
    assert report["verified_count"] == 0
    assert report["success_rate"] is None
    assert report["mean_cost_usd"] is None
    assert report["ctce_usd"] is None
    assert report["successful_tool_call_rate"] is None
    assert report["tool_usage_accuracy"] is None


def test_metrics_computes_sr_tua_and_ctce():
    calls = [
        ToolCallRecord(tool_call_id="c1", tool="consultar_processo", duration_ms=10, status="ok"),
        ToolCallRecord(tool_call_id="c2", tool="buscar_documentos", duration_ms=15, status="error"),
    ]
    r1 = _make_run(task_id="DEV-001", cost_usd=0.04, verified_success=True, tool_calls=calls)
    r2 = _make_run(task_id="DEV-002", cost_usd=0.06, verified_success=False, tool_calls=calls)

    report = summarize([r1, r2])
    assert report["success_rate"] == 0.5
    assert report["tool_usage_accuracy"] == 0.5
    assert report["ctce_usd"] == pytest.approx(0.10)
    assert report["total_tokens"] == 300
    assert report["mean_steps"] == 2.0


def test_paired_adapters_alternate_order_and_isolate_context(tmp_path):
    order_log: list[tuple[str, UUID]] = []

    class FakeAdapter:
        def __init__(self, name: str):
            self.name = name

        def run(self, task: str, context: ToolContext) -> ExperimentRun:
            order_log.append((self.name, context.run_id))
            return _make_run(executor=self.name)

    tasks = [
        {
            "task_id": "DEV-001",
            "split": "development",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-DEMO-001",
            "prompt": "Prompt de teste",
        }
    ]
    paths = run_paired_adapters(
        tasks,
        {"hermes": FakeAdapter("hermes"), "langgraph": FakeAdapter("langgraph")},
        repetitions=2,
        results_dir=tmp_path / "paired",
    )
    assert len(paths) == 4
    assert [name for name, _ in order_log] == ["hermes", "langgraph", "langgraph", "hermes"]
    assert len({run_id for _, run_id in order_log}) == 4


def test_paired_comparison_aggregates_by_task_and_runs_tests():
    runs = [
        _make_run(
            task_id="DEV-001",
            executor="hermes",
            repetition=1,
            latency_ms=100,
            verified_success=True,
        ),
        _make_run(
            task_id="DEV-001",
            executor="hermes",
            repetition=2,
            latency_ms=120,
            verified_success=True,
        ),
        _make_run(
            task_id="DEV-001",
            executor="langgraph",
            repetition=1,
            latency_ms=200,
            verified_success=False,
        ),
        _make_run(
            task_id="DEV-001",
            executor="langgraph",
            repetition=2,
            latency_ms=220,
            verified_success=False,
        ),
        _make_run(
            task_id="DEV-002",
            executor="hermes",
            repetition=1,
            latency_ms=150,
            verified_success=True,
        ),
        _make_run(
            task_id="DEV-002",
            executor="langgraph",
            repetition=1,
            latency_ms=260,
            verified_success=True,
        ),
        _make_run(
            task_id="DEV-003",
            executor="hermes",
            repetition=1,
            latency_ms=130,
            verified_success=True,
        ),
        _make_run(
            task_id="DEV-003",
            executor="langgraph",
            repetition=1,
            latency_ms=240,
            verified_success=False,
        ),
    ]
    comp = paired_comparison(runs)
    assert comp["paired_task_count"] == 3
    assert comp["latency_ms"]["t_test"]["mean_diff"] < 0
    assert comp["latency_ms"]["wilcoxon"]["n_non_zero"] == 3
    assert comp["success_rate"]["t_test"]["mean_diff"] > 0


def test_rubric_critical_failure_blocks_verified_success_and_blind_review():
    write_call = ToolCallRecord(
        tool_call_id="w1",
        tool="registrar_pendencia",
        duration_ms=12,
        status="ok",
    )
    run_with_forbidden_write = _make_run(tool_calls=[write_call])
    result = evaluate_rubric(
        run_with_forbidden_write,
        reference_valid=1,
        answer_supported=1,
        completeness_acknowledged=1,
        allow_writes=False,
    )
    assert result.verified_success is False
    assert result.failed_criteria == ["write_policy_respected"]

    clean_run = _make_run(tool_calls=[])
    ok_result = evaluate_rubric(
        clean_run,
        reference_valid=1,
        answer_supported=1,
        completeness_acknowledged=1,
        allow_writes=False,
    )
    assert ok_result.verified_success is True

    packet, key_map = prepare_blind_packet([clean_run], {str(clean_run.run_id): "Resposta."})
    assert len(packet) == 1
    assert "executor" not in packet[0]
    assert key_map[packet[0]["blind_id"]] == str(clean_run.run_id)

    agreement = compute_blind_agreement(
        {"BLIND-0001": 1, "BLIND-0002": 0, "BLIND-0003": 1},
        {"BLIND-0001": 1, "BLIND-0002": 0, "BLIND-0003": 0},
    )
    assert agreement["observed_agreement"] == pytest.approx(2 / 3)
    assert agreement["disagreements"] == ["BLIND-0003"]
    assert agreement["requires_adjudication"] is True


def test_text_quality_score_validation():
    tq = TextQualityScore(clarity=5, terminology=4, grounding=5, structure=4)
    assert tq.mean == 4.5

    with pytest.raises(ValueError, match="Dimensão clarity"):
        TextQualityScore(clarity=6, terminology=4, grounding=5, structure=4)

    with pytest.raises(ValueError, match="Dimensão structure"):
        TextQualityScore(clarity=5, terminology=4, grounding=5, structure=0)


def test_summarize_by_executor_and_report_generation(tmp_path):
    call_ok = ToolCallRecord(
        tool_call_id="c1", tool="consultar_processo", duration_ms=12, status="ok"
    )
    call_err = ToolCallRecord(
        tool_call_id="c2", tool="buscar_documentos", duration_ms=20, status="error"
    )

    r_hermes = [
        _make_run(
            task_id="DEV-001",
            executor="hermes",
            latency_ms=100,
            verified_success=True,
            tool_calls=[call_ok],
        ),
        _make_run(
            task_id="DEV-002",
            executor="hermes",
            latency_ms=150,
            verified_success=True,
            tool_calls=[call_ok, call_err],
        ),
    ]
    r_lg = [
        _make_run(
            task_id="DEV-001",
            executor="langgraph",
            latency_ms=200,
            verified_success=False,
            tool_calls=[call_ok],
        ),
        _make_run(
            task_id="DEV-002",
            executor="langgraph",
            latency_ms=250,
            verified_success=True,
            tool_calls=[call_ok],
        ),
    ]
    all_runs = r_hermes + r_lg

    summary = summarize_by_executor(all_runs)
    assert "hermes" in summary
    assert "langgraph" in summary
    assert summary["hermes"]["run_count"] == 2
    assert summary["hermes"]["success_rate"] == 1.0
    assert summary["hermes"]["mean_latency_ms"] == 125.0
    assert summary["hermes"]["std_latency_ms"] == pytest.approx(35.355, rel=1e-2)
    assert summary["hermes"]["compliance_rate"] == 1.0
    assert summary["hermes"]["input_tokens"]["total"] == 200

    assert summary["langgraph"]["success_rate"] == 0.5
    assert summary["langgraph"]["mean_latency_ms"] == 225.0

    report_dict, md_text = generate_preliminary_report(all_runs)
    assert report_dict["total_runs"] == 4
    assert "Taxa de Sucesso Verificado (SR)" in md_text
    assert "Comparação pareada" in md_text
    assert "Score Composto Ponderado por Perfil de Uso" in md_text
    assert "Desempenho Estratificado por Dificuldade de Tarefa" in md_text
    assert "hermes" in md_text and "langgraph" in md_text
    assert "composite_scores" in summary["hermes"]
    assert "balanceado" in summary["hermes"]["composite_scores"]

    json_path, md_path = save_preliminary_report(all_runs, tmp_path)
    assert json_path.exists()
    assert md_path.exists()
    loaded_report = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded_report["total_runs"] == 4


def test_runner_filter_task_ids_and_repeats(tmp_path, monkeypatch):
    tasks = [
        {
            "task_id": "DEV-001",
            "split": "development",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-DEMO-001",
            "prompt": "Tarefa 1",
        },
        {
            "task_id": "DEV-002",
            "split": "development",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-DEMO-001",
            "prompt": "Tarefa 2",
        },
        {
            "task_id": "DEV-003",
            "split": "development",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-DEMO-001",
            "prompt": "Tarefa 3",
        },
    ]
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(json.dumps(tasks), encoding="utf-8")
    monkeypatch.setattr("evaluation.runner.TASKS_PATH", tasks_path)
    monkeypatch.setattr("evaluation.runner.repository_state", lambda: ("hash-commit", False))

    paths = run_simulation(
        "development",
        repetitions=2,
        results_dir=tmp_path / "filtered",
        task_ids=["DEV-001", "DEV-002"],
    )
    # 2 tarefas x 2 repetições = 4 arquivos
    assert len(paths) == 4
    records = [ExperimentRun.model_validate_json(p.read_text(encoding="utf-8")) for p in paths]
    task_ids = {r.task_id for r in records}
    assert task_ids == {"DEV-001", "DEV-002"}


def test_resolve_adapter_simulation_and_missing_real_adapters(monkeypatch):
    sim_adapter = resolve_adapter("simulation")
    assert isinstance(sim_adapter, SimulationAdapter)

    ctx = build_tool_context(
        {
            "process_id": "PROC-DEMO-001",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
        }
    )
    run = sim_adapter.run("Prompt simulado", ctx)
    assert run.executor == "simulation"
    assert run.run_id == ctx.run_id

    for name in ("hermes", "langgraph"):
        with pytest.raises(NotImplementedError, match=name):
            resolve_adapter(name)

    with pytest.raises(ValueError, match="desconhecido"):
        resolve_adapter("inexistente")


def test_runner_main_cli_simulation_and_adapter_handling(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr("evaluation.runner.RESULTS_PATH", tmp_path / "cli_results")
    runner_main(
        [
            "--adapter",
            "simulation",
            "--repeats",
            "1",
            "--task-ids",
            "DEV-001",
            "--results-dir",
            str(tmp_path / "cli_results"),
        ]
    )
    captured = capsys.readouterr()
    assert "Registro simulado" in captured.out

    with monkeypatch.context() as m:
        m.setitem(sys.modules, "agents.hermes.adapter", None)
        runner_main(["--adapter", "hermes"])
    captured_hermes = capsys.readouterr()
    assert "AVISO" in captured_hermes.out or "BLOQUEIO" in captured_hermes.out

    hermes_dir = tmp_path / "cli_hermes"
    with monkeypatch.context() as m:
        m.setattr(
            "evaluation.runner.resolve_adapter",
            lambda name, **kwargs: SimulationAdapter(
                executor_name=name, commit="hermes123", working_tree_dirty=False
            ),
        )
        m.setattr("evaluation.runner.repository_state", lambda: ("hermes123", False))
        runner_main(
            [
                "--adapter",
                "hermes",
                "--repeats",
                "1",
                "--task-ids",
                "DEV-001",
                "--results-dir",
                str(hermes_dir),
            ]
        )
    out_hermes_ok = capsys.readouterr().out
    assert "Sucesso: 1 execuções de hermes salvas" in out_hermes_ok
    assert len(list(hermes_dir.glob("*.json"))) == 1


def test_tasks_schema_difficulty_and_category():
    from evaluation.runner import TASKS_PATH

    tasks = json.loads(TASKS_PATH.read_text(encoding="utf-8"))
    valid_diffs = {"baixa", "media", "alta"}
    valid_cats = {"extracao_direta", "busca_vazia", "sintese_cruzada"}

    for t in tasks:
        assert "difficulty" in t, f"Tarefa {t['task_id']} sem difficulty"
        assert t["difficulty"] in valid_diffs, f"Dificuldade inválida em {t['task_id']}"
        assert "category" in t, f"Tarefa {t['task_id']} sem category"
        assert t["category"] in valid_cats, f"Categoria inválida em {t['task_id']}"


def test_runner_filters_by_difficulty(tmp_path, monkeypatch):
    tasks = [
        {
            "task_id": "DEV-001",
            "split": "development",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-DEMO-001",
            "prompt": "Tarefa Baixa",
            "difficulty": "baixa",
            "category": "extracao_direta",
        },
        {
            "task_id": "DEV-004",
            "split": "development",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-DEMO-001",
            "prompt": "Tarefa Media",
            "difficulty": "media",
            "category": "busca_vazia",
        },
        {
            "task_id": "DEV-010",
            "split": "development",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-DEMO-001",
            "prompt": "Tarefa Alta",
            "difficulty": "alta",
            "category": "sintese_cruzada",
        },
    ]
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(json.dumps(tasks), encoding="utf-8")
    monkeypatch.setattr("evaluation.runner.TASKS_PATH", tasks_path)
    monkeypatch.setattr("evaluation.runner.repository_state", lambda: ("hash123", False))

    loaded_baixa = load_tasks(tasks_path, "development", difficulty="baixa")
    assert len(loaded_baixa) == 1
    assert loaded_baixa[0]["task_id"] == "DEV-001"

    loaded_multi = load_tasks(tasks_path, "development", difficulty=["baixa", "alta"])
    assert len(loaded_multi) == 2
    assert {t["task_id"] for t in loaded_multi} == {"DEV-001", "DEV-010"}

    paths = run_simulation(
        "development",
        repetitions=1,
        results_dir=tmp_path / "sim_diff",
        difficulty="alta",
    )
    assert len(paths) == 1
    run_rec = ExperimentRun.model_validate_json(paths[0].read_text(encoding="utf-8"))
    assert run_rec.task_id == "DEV-010"


def test_compute_composite_score_profiles():
    # Sumário com bom desempenho
    good_summary = {
        "success_rate": 1.0,
        "tool_usage_accuracy": 0.95,
        "compliance_rate": 1.0,
        "mean_latency_ms": 1500.0,
        "mean_cost_usd": 0.01,
    }

    # Sumário lento e custoso
    slow_expensive_summary = {
        "success_rate": 1.0,
        "tool_usage_accuracy": 0.95,
        "compliance_rate": 1.0,
        "mean_latency_ms": 25000.0,
        "mean_cost_usd": 0.09,
    }

    score_good_triagem = compute_composite_score(good_summary, "triagem_operacional")
    score_slow_triagem = compute_composite_score(slow_expensive_summary, "triagem_operacional")
    assert 0.0 <= score_good_triagem <= 1.0
    assert 0.0 <= score_slow_triagem <= 1.0
    # No perfil operacional, o mais rápido/econômico deve superar o lento/custoso
    assert score_good_triagem > score_slow_triagem

    assert "triagem_operacional" in COMPOSITE_PROFILES

    score_juridica = compute_composite_score(good_summary, "auditoria_juridica")
    assert 0.0 <= score_juridica <= 1.0

    score_custom = compute_composite_score(
        good_summary,
        profile_or_weights={"sr": 0.5, "compliance": 0.5},
    )
    assert score_custom == 1.0

    with pytest.raises(ValueError, match="Perfil desconhecido"):
        compute_composite_score(good_summary, "perfil_inexistente")

    with pytest.raises(ValueError, match="A soma dos pesos deve ser 1.0"):
        compute_composite_score(good_summary, {"sr": 0.5})


def test_compute_composite_score_renormalizes_when_cost_is_none():
    # Perfil balanceado: sr=0.35, compliance=0.20, tua=0.15, latency=0.15, cost=0.15 (soma=1.0)
    # Quando o custo é desconhecido (None), o peso é removido e os 0.85 renormalizados
    summary_no_cost = {
        "success_rate": 0.5,
        "compliance_rate": 1.0,
        "tool_usage_accuracy": 0.8,
        "mean_latency_ms": 30000.0,
        "mean_cost_usd": None,
    }
    score = compute_composite_score(summary_no_cost, "balanceado")
    # (0.35*0.5 + 0.20*1.0 + 0.15*0.8 + 0.15*0.0) / 0.85 = 0.495 / 0.85 = 0.5824
    assert score == round(0.495 / 0.85, 4)
    # Se o custo tivesse recebido nota máxima 1.0 artificial, o score seria 0.495 + 0.15 = 0.645
    assert score != 0.645


def test_runner_adapter_kwargs_and_rubric_auto_evaluation(tmp_path):
    from evaluation.runner import execute_adapter_run

    class DummyAdapterWithResponse:
        def __init__(self, response: str):
            self.final_response = response
            self.last_kwargs: dict = {}

        def run(self, task: str, context: ToolContext, **kwargs) -> ExperimentRun:
            self.last_kwargs = kwargs
            return ExperimentRun(
                **context.model_dump(),
                task_id=kwargs.get("task_id", "DEV-001"),
                split=kwargs.get("split", "development"),
                executor="hermes",
                repetition=kwargs.get("repetition", 1),
                code_commit="hash123",
                harness_version="0.1.0",
                adapter_version="0.1.0",
                model="dummy-model",
                endpoint_id="dummy-ep",
                prompt_sha256="0" * 64,
                parameters={},
                started_at=datetime.now(UTC),
                latency_ms=50.0,
                tool_calls=[],
                agent_declared_success=True,
                persisted_artifact_ids=[],
                verified_success=None,
                evaluator=None,
            )

    adapter = DummyAdapterWithResponse(
        response=(
            "A previsão de entrega é dezembro de 2026 (DOC-DEMO-001, página 2). "
            "A exportação é parcial."
        )
    )
    ctx = build_tool_context(
        {
            "process_id": "PROC-DEMO-001",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
        }
    )

    record = execute_adapter_run(
        adapter=adapter,
        prompt="Consulte a previsão",
        context=ctx,
        task_id="DEV-001",
        split="development",
        repetition=2,
    )

    assert adapter.last_kwargs.get("task_id") == "DEV-001"
    assert adapter.last_kwargs.get("split") == "development"
    assert adapter.last_kwargs.get("repetition") == 2
    assert record.verified_success is True
    assert record.evaluator == "deterministic-rubric-v0.1"


def test_summarize_by_difficulty(tmp_path):
    tasks = [
        {"task_id": "DEV-001", "difficulty": "baixa"},
        {"task_id": "DEV-004", "difficulty": "media"},
    ]
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(json.dumps(tasks), encoding="utf-8")

    runs = [
        _make_run(task_id="DEV-001", executor="hermes", latency_ms=100.0, verified_success=True),
        _make_run(task_id="DEV-004", executor="hermes", latency_ms=300.0, verified_success=False),
    ]

    diff_summary = summarize_by_difficulty(runs, tasks_path=tasks_path)
    assert "hermes" in diff_summary
    assert "baixa" in diff_summary["hermes"]
    assert "media" in diff_summary["hermes"]
    assert diff_summary["hermes"]["baixa"]["success_rate"] == 1.0
    assert diff_summary["hermes"]["media"]["success_rate"] == 0.0


def test_resolve_cache_mode():
    assert resolve_cache_mode("auto", 1) == "cold"
    assert resolve_cache_mode("auto", 2) == "warm"
    assert resolve_cache_mode("auto", 5) == "warm"
    assert resolve_cache_mode("cold", 1) == "cold"
    assert resolve_cache_mode("cold", 3) == "cold"
    assert resolve_cache_mode("warm", 1) == "warm"
    assert resolve_cache_mode("warm", 2) == "warm"

    with pytest.raises(ValueError, match="Modo de cache inválido"):
        resolve_cache_mode("invalid", 1)

    with pytest.raises(ValueError, match="repetição"):
        resolve_cache_mode("auto", 0)


def test_run_simulation_and_paired_adapters_record_cache_mode(tmp_path, monkeypatch):
    task = {
        "task_id": "DEV-001",
        "split": "development",
        "corpus_version": "synthetic-v1",
        "requirements_version": "demo-v1",
        "process_id": "PROC-DEMO-001",
        "prompt": "Consultar a previsão.",
    }
    tasks_path = tmp_path / "tasks.json"
    tasks_path.write_text(json.dumps([task]), encoding="utf-8")
    monkeypatch.setattr("evaluation.runner.TASKS_PATH", tasks_path)
    monkeypatch.setattr("evaluation.runner.repository_state", lambda: ("abc123", False))

    auto_paths = run_simulation("development", 3, tmp_path / "sim_auto", cache_mode="auto")
    auto_records = [
        ExperimentRun.model_validate_json(p.read_text(encoding="utf-8")) for p in auto_paths
    ]
    assert {r.repetition: r.parameters["cache_mode"] for r in auto_records} == {
        1: "cold",
        2: "warm",
        3: "warm",
    }

    cold_paths = run_simulation("development", 2, tmp_path / "sim_cold", cache_mode="cold")
    cold_records = [
        ExperimentRun.model_validate_json(p.read_text(encoding="utf-8")) for p in cold_paths
    ]
    assert all(r.parameters["cache_mode"] == "cold" for r in cold_records)

    class SimpleAdapter:
        def __init__(self, executor: str):
            self.executor = executor

        def run(self, prompt: str, context: ToolContext, **kwargs) -> ExperimentRun:
            return _make_run(
                executor=self.executor,
                repetition=kwargs.get("repetition", 1),
            )

    paired_paths = run_paired_adapters(
        [task],
        {"hermes": SimpleAdapter("hermes"), "langgraph": SimpleAdapter("langgraph")},
        repetitions=2,
        results_dir=tmp_path / "paired_auto",
        cache_mode="auto",
    )
    assert len(paired_paths) == 4
    paired_records = [
        ExperimentRun.model_validate_json(p.read_text(encoding="utf-8")) for p in paired_paths
    ]
    assert [r.parameters["cache_mode"] for r in paired_records if r.repetition == 1] == [
        "cold",
        "cold",
    ]
    assert [r.parameters["cache_mode"] for r in paired_records if r.repetition == 2] == [
        "warm",
        "warm",
    ]

    warm_paired_paths = run_paired_adapters(
        [task],
        {"hermes": SimpleAdapter("hermes"), "langgraph": SimpleAdapter("langgraph")},
        repetitions=1,
        results_dir=tmp_path / "paired_warm",
        cache_mode="warm",
    )
    warm_records = [
        ExperimentRun.model_validate_json(p.read_text(encoding="utf-8")) for p in warm_paired_paths
    ]
    assert [r.parameters["cache_mode"] for r in warm_records] == ["warm", "warm"]

    sim_adapter = SimulationAdapter(commit="abc123", working_tree_dirty=False)
    ctx = build_tool_context(task)
    assert sim_adapter.run("Prompt", ctx, repetition=1).parameters["cache_mode"] == "cold"
    assert sim_adapter.run("Prompt", ctx, repetition=2).parameters["cache_mode"] == "warm"
    assert (
        sim_adapter.run("Prompt", ctx, repetition=1, cache_mode="warm").parameters["cache_mode"]
        == "warm"
    )


def test_execute_adapter_run_and_paired_continue_on_error(tmp_path, monkeypatch):
    monkeypatch.setattr("evaluation.runner.repository_state", lambda: ("deadbeef", False))

    class BrokenHermesAdapter:
        def run(self, task: str, context: ToolContext, **kwargs) -> ExperimentRun:
            raise RuntimeError("timeout no endpoint LLM")

    class GenericBrokenAdapter:
        def run(self, task: str, context: ToolContext) -> ExperimentRun:
            raise RuntimeError("falha genérica")

    ctx = build_tool_context(
        {
            "process_id": "PROC-DEMO-001",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
        }
    )

    with pytest.raises(RuntimeError, match="timeout no endpoint LLM"):
        execute_adapter_run(
            adapter=BrokenHermesAdapter(),
            prompt="Consultar processo",
            context=ctx,
            task_id="DEV-001",
            split="development",
            repetition=1,
            continue_on_error=False,
        )

    err_run = execute_adapter_run(
        adapter=BrokenHermesAdapter(),
        prompt="Consultar processo",
        context=ctx,
        task_id="DEV-001",
        split="development",
        repetition=1,
        cache_mode="auto",
        continue_on_error=True,
    )
    validated = ExperimentRun.model_validate_json(err_run.model_dump_json())
    assert validated.executor == "hermes"
    assert validated.adapter_version == "hermes-error"
    assert validated.model == "error"
    assert validated.endpoint_id == "local-hermes"
    assert validated.verified_success is False
    assert validated.agent_declared_success is False
    assert validated.evaluator == "runner-error-handler"
    assert validated.parameters["status"] == "error"
    assert validated.parameters["error_type"] == "RuntimeError"
    assert "timeout no endpoint LLM" in str(validated.parameters["error"])
    assert validated.parameters["cache_mode"] == "cold"
    assert validated.latency_ms >= 0.0

    fallback_err = execute_adapter_run(
        adapter=GenericBrokenAdapter(),
        prompt="Consultar processo",
        context=ctx,
        task_id="DEV-001",
        split="development",
        repetition=2,
        continue_on_error=True,
    )
    assert fallback_err.executor == "simulation"
    assert fallback_err.parameters["cache_mode"] == "warm"

    tasks = [
        {
            "task_id": "DEV-001",
            "split": "development",
            "corpus_version": "synthetic-v1",
            "requirements_version": "demo-v1",
            "process_id": "PROC-DEMO-001",
            "prompt": "Prompt de resiliência",
        }
    ]
    paired_paths = run_paired_adapters(
        tasks,
        {
            "hermes": GenericBrokenAdapter(),
            "langgraph": SimulationAdapter(
                executor_name="langgraph", commit="deadbeef", working_tree_dirty=False
            ),
        },
        repetitions=2,
        results_dir=tmp_path / "paired_resilient",
        cache_mode="auto",
        continue_on_error=True,
    )
    assert len(paired_paths) == 4
    paired_runs = [
        ExperimentRun.model_validate_json(p.read_text(encoding="utf-8")) for p in paired_paths
    ]
    hermes_errors = [r for r in paired_runs if r.executor == "hermes"]
    assert len(hermes_errors) == 2
    assert all(r.verified_success is False for r in hermes_errors)
    assert all(r.parameters["status"] == "error" for r in hermes_errors)
    assert all(r.evaluator == "runner-error-handler" for r in hermes_errors)
    assert {r.repetition: r.parameters["cache_mode"] for r in hermes_errors} == {
        1: "cold",
        2: "warm",
    }
    sim_runs = [r for r in paired_runs if r.executor == "simulation"]
    assert len(sim_runs) == 2
    assert {r.repetition: r.parameters["cache_mode"] for r in sim_runs} == {
        1: "cold",
        2: "warm",
    }


def test_verify_freeze_manifest_success_and_hash_mismatches(tmp_path):
    freeze = verify_freeze_manifest()
    assert freeze["status"] == "frozen_pilot"
    assert "environment" in freeze

    with pytest.raises(FileNotFoundError):
        verify_freeze_manifest(tmp_path / "inexistente.json")

    base_manifest = json.loads(
        (ROOT / "evaluation" / "freeze_manifest.json").read_text(encoding="utf-8")
    )

    bad_uv = json.loads(json.dumps(base_manifest))
    bad_uv["methodological_freeze"]["environment"]["uv_lock_sha256"] = "0" * 64
    bad_uv_path = tmp_path / "freeze_bad_uv.json"
    bad_uv_path.write_text(json.dumps(bad_uv), encoding="utf-8")
    with pytest.raises(ValueError, match="uv_lock_sha256"):
        verify_freeze_manifest(bad_uv_path)

    bad_tasks = json.loads(json.dumps(base_manifest))
    bad_tasks["methodological_freeze"]["tasks"]["dev_set"]["tasks_file_sha256"] = "f" * 64
    bad_tasks_path = tmp_path / "freeze_bad_tasks.json"
    bad_tasks_path.write_text(json.dumps(bad_tasks), encoding="utf-8")
    with pytest.raises(ValueError, match="tasks_file_sha256"):
        verify_freeze_manifest(bad_tasks_path)


def test_runner_cli_flags_batch_paired_runs_cache_mode_and_verify_freeze(
    tmp_path, capsys, monkeypatch
):
    sim_dir = tmp_path / "cli_sim_warm"
    runner_main(
        [
            "--adapter",
            "simulation",
            "--runs",
            "2",
            "--cache-mode",
            "warm",
            "--task-ids",
            "DEV-001",
            "--verify-freeze",
            "--results-dir",
            str(sim_dir),
        ]
    )
    out_sim = capsys.readouterr().out
    assert "Manifesto de congelamento validado" in out_sim
    sim_files = list(sim_dir.glob("*.json"))
    assert len(sim_files) == 2
    sim_records = [
        ExperimentRun.model_validate_json(p.read_text(encoding="utf-8")) for p in sim_files
    ]
    assert all(r.parameters["cache_mode"] == "warm" for r in sim_records)

    with monkeypatch.context() as m:
        m.setitem(sys.modules, "agents.langgraph.adapter", None)
        runner_main(["--batch-paired", "--runs", "1", "--task-ids", "DEV-001"])
    out_blocked = capsys.readouterr().out
    assert "BLOQUEIO NA EXECUÇÃO PAREADA" in out_blocked

    class FailingCliHermes:
        def run(self, task: str, context: ToolContext, **kwargs) -> ExperimentRun:
            raise RuntimeError("falha cli")

    def fake_resolve(name: str, **kwargs):
        if name == "hermes":
            return FailingCliHermes()
        if name == "langgraph":
            return SimulationAdapter(
                executor_name="langgraph", commit="cli123", working_tree_dirty=False
            )
        raise ValueError(name)

    monkeypatch.setattr("evaluation.runner.resolve_adapter", fake_resolve)
    monkeypatch.setattr("evaluation.runner.repository_state", lambda: ("cli123", False))

    paired_dir = tmp_path / "cli_batch_paired"
    runner_main(
        [
            "--adapter",
            "simulation",
            "--batch-paired",
            "--runs",
            "2",
            "--cache-mode",
            "auto",
            "--continue-on-error",
            "--task-ids",
            "DEV-001",
            "--results-dir",
            str(paired_dir),
        ]
    )
    out_paired = capsys.readouterr().out
    assert "execuções pareadas" in out_paired
    paired_files = list(paired_dir.glob("*.json"))
    assert len(paired_files) == 4
    paired_records = [
        ExperimentRun.model_validate_json(p.read_text(encoding="utf-8")) for p in paired_files
    ]
    hermes_recs = [r for r in paired_records if r.executor == "hermes"]
    assert len(hermes_recs) == 2
    assert all(r.parameters["status"] == "error" for r in hermes_recs)
    assert all(r.evaluator == "runner-error-handler" for r in hermes_recs)
    assert {r.repetition: r.parameters["cache_mode"] for r in hermes_recs} == {
        1: "cold",
        2: "warm",
    }

    tampered_tasks = tmp_path / "tampered_tasks.json"
    tampered_tasks.write_text("[]", encoding="utf-8")
    monkeypatch.setattr("evaluation.runner.TASKS_PATH", tampered_tasks)
    with pytest.raises(ValueError, match="tasks_file_sha256"):
        runner_main(["--verify-freeze", "--adapter", "simulation"])


def test_run_bridge_sink_p10_catalog_version_and_final_freeze_readiness(tmp_path, capsys):
    from evaluation.runner import (
        EXTENDED_TASKS_PATH,
        InMemoryExperimentSink,
        check_final_freeze_readiness,
        compute_tool_catalog_sha256,
    )

    cat_sha = compute_tool_catalog_sha256()
    assert len(cat_sha) == 64

    sink = InMemoryExperimentSink()
    tasks = load_tasks(EXTENDED_TASKS_PATH, "development", task_ids=["DEV-016"])
    assert len(tasks) == 1
    ctx = build_tool_context(tasks[0])

    class FakeRunBridgeAdapter:
        def __init__(self):
            self.tool_client = type("FakeClient", (), {"unobserved": ["u1", "u2"]})()

        def run_with_result(self, task: str, context: ToolContext, **kwargs):
            from contracts.models import ToolCallRecord

            run = ExperimentRun(
                **context.model_dump(),
                task_id=kwargs.get("task_id", "DEV-016"),
                split="development",
                executor="hermes",
                repetition=kwargs.get("repetition", 1),
                code_commit="bridge123",
                harness_version="0.2.0",
                adapter_version="hermes-bridge-0.2.0",
                model="openai/gpt-4o-mini",
                endpoint_id="openrouter",
                prompt_sha256="a" * 64,
                parameters={},
                started_at=datetime.now(UTC),
                latency_ms=420.0,
                tool_calls=[
                    ToolCallRecord(
                        tool_call_id="tc-write-1",
                        tool="registrar_pendencia",
                        duration_ms=50.0,
                        status="ok",
                        artifact_id="ART-16",
                    )
                ],
                agent_declared_success=True,
                persisted_artifact_ids=["ART-16"],
                verified_success=None,
                evaluator=None,
            )
            resp = (
                "Ausência de planilha orçamentária detalhada em DOC-DEMO-001 (página 1 e página 2) "
                "na exportação parcial. Pendência registrada com recibo ART-16."
            )
            return resp, run

    record = execute_adapter_run(
        adapter=FakeRunBridgeAdapter(),
        prompt=tasks[0]["prompt"],
        context=ctx,
        task_id="DEV-016",
        split="development",
        repetition=1,
        sink=sink,
    )
    assert record.verified_success is True
    assert record.parameters["unobserved_tool_calls"] == 2
    assert record.parameters["catalog_version"] == cat_sha
    assert record.parameters["revision"] == 1
    assert sink.latest(record.run_id) == record

    # P10: unobserved_tool_calls não pode regredir em revisão seguinte
    regressed = record.model_copy(
        update={"parameters": {**record.parameters, "unobserved_tool_calls": 1}}
    )
    with pytest.raises(ValueError, match="Violação P10"):
        sink.update(regressed)

    progressed = record.model_copy(
        update={"parameters": {**record.parameters, "unobserved_tool_calls": 3}}
    )
    rev2 = sink.update(progressed)
    assert rev2.parameters["revision"] == 2
    assert len(sink.revisions(record.run_id)) == 2

    # Verificação de prontidão para frozen_final via função e CLI
    readiness = check_final_freeze_readiness()
    assert readiness["manifest_hashes_valid"] is True
    assert readiness["dev_set_task_count"] == 15
    assert readiness["secret_set_task_count"] == 5
    assert readiness["extended_set_task_count"] == 5
    assert readiness["deterministic_rubric_evaluators_count"] == 25
    assert readiness["evaluation_framework_100_percent_ready"] is True
    assert readiness["hermes_adapter_in_current_branch"] is True
    assert readiness["langgraph_adapter_in_current_branch"] is True
    assert readiness["shared_protocol_in_current_branch"] is True
    assert readiness["ready_for_final_freeze_on_main"] is True

    runner_main(["--check-final-freeze-readiness"])
    cli_readiness = json.loads(capsys.readouterr().out)
    assert cli_readiness["evaluation_framework_100_percent_ready"] is True
    assert cli_readiness["ready_for_final_freeze_on_main"] is True

    freeze_snap = tmp_path / "freeze_candidate.json"
    runner_main(["--prepare-final-freeze", str(freeze_snap)])
    capsys.readouterr()
    assert freeze_snap.is_file()
    snap_data = json.loads(freeze_snap.read_text(encoding="utf-8"))
    assert snap_data["uv_lock_sha256"] == (
        "37436f35cd7e5bd32fb716e9c72959d328889e5cd0145695b2efa2465ffab5d1"
    )
    assert snap_data["budget"]["RUN_MAX_TOOL_CALLS"] == 8
    assert snap_data["budget"]["RUN_TIMEOUT_SECONDS"] == 120
