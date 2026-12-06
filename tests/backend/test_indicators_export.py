"""O: indicadores de uma exportação real confrontados com SQL direto nas tabelas canônicas."""

import json
import statistics
from uuid import uuid4

import pytest
from sqlalchemy import and_, event, exists, func, or_, select
from sqlalchemy.exc import SQLAlchemyError

from scripts import export_chat, indicators
from services.backend import schema
from tests.backend.test_a2 import call, result
from tests.backend.test_tool_calls import write_body

artifacts, runs = schema.artifacts, schema.runs
logical = schema.logical_tool_calls
attempts = schema.physical_tool_attempts
phases = schema.physical_tool_phases
WRITES = ("registrar_pendencia", "salvar_minuta")


@pytest.fixture(autouse=True)
def long_lease(monkeypatch):
    # O cenário faz várias chamadas; a reserva padrão de 60 s pode expirar em máquina lenta.
    monkeypatch.setenv("RUN_LEASE_SECONDS", "3600")


def post(client, tool, body, identity):
    return client.post(f"/tools/{tool}", headers={"X-Tool-Call-Id": identity}, json=body)


def exported(engine, tmp_path, **filters):
    path = tmp_path / f"indicators-{uuid4()}.jsonl"
    export_chat.export_file(engine, path, kind="all", **filters)
    return indicators.load_runs(path.read_text(encoding="utf-8").splitlines())


def same_call(table):
    return and_(table.c.run_id == logical.c.run_id, table.c.tool_call_id == logical.c.tool_call_id)


def ok(table):
    return and_(table.c.http_status >= 200, table.c.http_status < 300)


def failed(table):
    return or_(table.c.http_status >= 400, table.c.response_state == "interrupted")


def unknown(table):
    return and_(table.c.http_status.is_(None), table.c.response_state != "interrupted")


def sql_count(conn, *conditions, table=logical):
    return conn.execute(select(func.count()).select_from(table).where(*conditions)).scalar_one()


def has_attempt(*conditions, alias=attempts):
    return exists().where(same_call(alias), *conditions)


def test_indicators_match_sql_for_real_runs(client, context, corpus, engine, tmp_path):
    body = write_body(context, corpus, content="Minuta sintética")
    # Leitura bem-sucedida e leitura com erro de domínio (404), cada uma sem retry.
    assert post(client, "consultar_processo", context, "read-ok").status_code == 200
    missing = {**context, "document_id": "DOC-INEXISTENTE"}
    assert post(client, "ler_documento", missing, "read-err").status_code == 404
    # Escrita com perda da resposta pós-commit (503) e retry que recebe o replay (200).
    reads = []

    def lost_receipt(conn, cursor, statement, parameters, execution_context, many):
        if "FROM artifacts" in statement:
            reads.append(statement)
            if len(reads) == 3:
                raise SQLAlchemyError("PRIVATE-O-POSTCOMMIT")

    event.listen(engine, "before_cursor_execute", lost_receipt)
    try:
        assert post(client, "salvar_minuta", body, "write-retry").status_code == 503
    finally:
        event.remove(engine, "before_cursor_execute", lost_receipt)
    assert post(client, "salvar_minuta", body, "write-retry").json()["replayed"] is True
    # Segunda escrita normal, com outra chave de idempotência.
    other = write_body(context, corpus, key="draft-2", content="Outra minuta sintética")
    assert post(client, "salvar_minuta", other, "write-ok").status_code == 200
    with engine.connect() as conn:
        written = dict(
            conn.execute(
                select(attempts.c.tool_call_id, phases.c.artifact_id)
                .join(phases, phases.c.attempt_id == attempts.c.attempt_id)
                .where(phases.c.phase == "effect_confirmed")
            ).all()
        )
    assert set(written) == {"write-retry", "write-ok"}
    declared = result(context, [], ids=written.values(), status="failed")
    declared["experiment"]["tool_calls"] = [
        call("read-ok"),
        call("read-err", "ler_documento", "error"),
        call("write-retry", "salvar_minuta", "ok", written["write-retry"]),
        call("write-ok", "salvar_minuta", "ok", written["write-ok"]),
    ]
    declared["experiment"]["parameters"] = {"unobserved_tool_calls": 2}
    declared["error_code"] = "adapter_error"
    response = client.post(f"/runs/{context['run_id']}/result", json=declared)
    assert response.status_code == 200, response.text
    # Segundo run permanece na fila: não iniciado, fora do denominador de runs encerradas.
    queued = client.post(
        "/runs",
        headers=client.operator_headers,
        json={
            **{
                k: getattr(corpus[0], k)
                for k in ("process_id", "corpus_version", "requirements_version")
            },
            "task": "Tarefa na fila",
            "task_id": "DEV-002",
            "idempotency_key": str(uuid4()),
        },
    )
    assert queued.status_code == 202, queued.text

    report = indicators.compute(exported(engine, tmp_path))

    with engine.connect() as conn:
        # 1. Sucesso lógico: algum 2xx / (sucesso + falha com desfecho conhecido em todas).
        success = sql_count(conn, has_attempt(ok(attempts), alias=attempts))
        failure = sql_count(
            conn,
            has_attempt(),
            ~has_attempt(ok(attempts)),
            ~has_attempt(unknown(attempts)),
        )
        block = report["logical_success"]
        assert (block["numerator"], block["denominator"]) == (success, success + failure)
        assert block["gaps"]["chamadas_sem_tentativa_fisica"] == sql_count(conn, ~has_attempt())
        # 2. Erro por tentativa: >=400 ou interrompida / tentativas com desfecho.
        mine = attempts.c.run_id.is_not(None)  # o export só traz tentativas atribuídas a run
        errors = sql_count(conn, mine, failed(attempts), table=attempts)
        known = sql_count(conn, mine, ~unknown(attempts), table=attempts)
        block = report["attempt_error"]
        assert (block["numerator"], block["denominator"]) == (errors, known)
        assert block["gaps"]["tentativas_sem_desfecho"] == sql_count(
            conn, mine, unknown(attempts), table=attempts
        )
        # 3. Retry: falha seguida, por início, de 2xx / chamadas com alguma falha.
        later = attempts.alias("later")
        first_fail = attempts.alias("first_fail")
        with_failure = sql_count(conn, has_attempt(failed(first_fail), alias=first_fail))
        recovered = sql_count(
            conn,
            exists().where(
                same_call(first_fail),
                failed(first_fail),
                same_call(later),
                ok(later),
                later.c.started_at > first_fail.c.started_at,
            ),
        )
        block = report["retry_recovery"]
        assert (block["numerator"], block["denominator"]) == (recovered, with_failure)
        retried_alias = attempts.alias("retried")
        retried = sql_count(
            conn,
            exists().where(
                same_call(first_fail),
                failed(first_fail),
                same_call(retried_alias),
                retried_alias.c.started_at > first_fail.c.started_at,
            ),
        )
        assert block["calls_with_new_attempt"] == retried == 1
        # 4. Efeito confirmado nas escritas elegíveis.
        effect = phases.alias("effect")
        eff_attempt = attempts.alias("eff_attempt")
        confirmed_cond = exists().where(
            same_call(eff_attempt),
            eff_attempt.c.attempt_id == effect.c.attempt_id,
            effect.c.phase == "effect_confirmed",
        )
        write_cond = logical.c.tool.in_(WRITES)
        confirmed = sql_count(conn, write_cond, confirmed_cond)
        eligible = confirmed + sql_count(
            conn,
            write_cond,
            ~confirmed_cond,
            has_attempt(),
            ~has_attempt(unknown(attempts)),
        )
        block = report["confirmed_effect"]
        assert (block["numerator"], block["denominator"]) == (confirmed, eligible)
        replay_rows = sql_count(
            conn,
            phases.c.phase == "effect_confirmed",
            phases.c.replayed.is_(True),
            table=phases,
        )
        assert block["replay_phases"] == replay_rows
        stored = sql_count(conn, table=artifacts)
        effect_artifacts = conn.execute(
            select(func.count(func.distinct(phases.c.artifact_id))).where(
                phases.c.phase == "effect_confirmed"
            )
        ).scalar_one()
        assert stored == effect_artifacts == 2
        assert block["gaps"]["fases_com_artefato_fora_da_exportacao"] == 0
        # 5. Runs encerrados / runs iniciados, por status.
        by_status = dict(
            conn.execute(
                select(runs.c.status, func.count())
                .where(runs.c.started_at.is_not(None))
                .group_by(runs.c.status)
            ).all()
        )
        block = report["finished_runs"]
        closed = sum(by_status.get(s, 0) for s in ("succeeded", "failed", "timed_out"))
        assert (block["numerator"], block["denominator"]) == (closed, sum(by_status.values()))
        assert block["distribution"]["failed"] == by_status.get("failed", 0)
        assert block["gaps"]["runs_ativos_sem_inicio"] == sql_count(
            conn,
            runs.c.status.in_(("queued", "running")),
            runs.c.started_at.is_(None),
            table=runs,
        )
        # 6. Iterações: chamadas lógicas por run encerrado.
        per_run = [
            sql_count(conn, logical.c.run_id == rid)
            for (rid,) in conn.execute(
                select(runs.c.run_id).where(runs.c.status.in_(("succeeded", "failed", "timed_out")))
            )
        ]
        block = report["iterations"]
        assert block["value"]["median"] == statistics.median(per_run)
        assert (block["numerator"], block["denominator"]) == (sum(per_run), len(per_run))
        # Valores esperados cenário (mecanismo, não só igualdade com o SQL).
        assert (success, success + failure) == (3, 4)  # read-ok, write-retry, write-ok / +read-err
        assert (errors, known) == (2, 5) and (recovered, with_failure) == (1, 2)
        assert (confirmed, eligible) == (2, 2) and replay_rows == 1

    # 7. Sem --include-content o indicador é nulo; com ele, confronta o resultado armazenado.
    assert report["unobserved_calls"]["value"] is None
    assert report["unobserved_calls"]["null_reason"] == "export sem --include-content"
    private = indicators.compute(exported(engine, tmp_path, include_content=True))[
        "unobserved_calls"
    ]
    with engine.connect() as conn:
        stored_result = conn.execute(
            select(runs.c.result).where(runs.c.run_id == context["run_id"])
        ).scalar_one()
    experiment = stored_result["experiment"]
    assert experiment["parameters"]["unobserved_tool_calls"] == 2
    assert (private["numerator"], private["denominator"]) == (2, 2 + len(experiment["tool_calls"]))
    assert private["value"] == 2 / 6
    assert "PRIVATE-O" not in json.dumps(report)
