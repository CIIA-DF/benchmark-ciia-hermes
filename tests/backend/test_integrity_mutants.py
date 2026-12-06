"""Regressões dirigidas a mutantes sobreviventes (review.md, seção 2).

Cada teste isola uma única condição: o histórico é válido exceto por um campo. Os valores
são sintéticos e o literal 1_048_576 é usado de propósito para não herdar uma mutação da
constante MAX_BODY_BYTES.
"""

import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import delete, select, update

from contracts.models import ToolCallRecord, ToolContext
from services.backend.artifact_integrity import validate_artifact
from services.backend.errors import ToolFailure
from services.backend.http_boundary import HTTPBoundary
from services.backend.result_integrity import validate_experiment_history
from services.backend.schema import (
    artifacts,
    logical_tool_calls,
    physical_tool_attempts,
    physical_tool_phases,
    runs,
    tool_calls,
)
from tests.backend.test_experiment_runs import make_run
from tests.backend.test_tool_calls import write_body

ONE_MIB = 1_048_576
OTHER_HASH = "e" * 64
INCONSISTENT = "Artefato não corresponde ao efeito da chamada."
UNCONFIRMED = "Sucesso declarado sem confirmação observada."


# --- helpers ------------------------------------------------------------------------------


def start_run(client, corpus):
    process, _ = corpus
    created = client.post(
        "/runs",
        headers=client.operator_headers,
        json={
            "process_id": process.process_id,
            "corpus_version": process.corpus_version,
            "requirements_version": process.requirements_version,
            "task": "Tarefa fictícia",
            "task_id": "DEV-002",
            "idempotency_key": str(uuid4()),
        },
    )
    assert created.status_code == 202, created.text
    claim = client.post(
        "/runs/claim", headers=client.worker_headers, json={"executor": "simulation"}
    )
    assert claim.status_code == 200, claim.text
    return claim.json()["context"], claim.json()["run_token"]


def write_pendency(client, context, corpus, token=None, call_id="w-1"):
    headers = {"X-Tool-Call-Id": call_id}
    if token is not None:
        headers["X-Run-Token"] = token
    payload = {
        **write_body(context, corpus, key="k-" + call_id),
        "requirement_id": "REQ-DEMO-001",
    }
    response = client.post("/tools/registrar_pendencia", headers=headers, json=payload)
    assert response.status_code == 200, response.text
    return response.json()["artifact_id"]


def read_call(client, context, call_id):
    response = client.post(
        "/tools/consultar_processo", headers={"X-Tool-Call-Id": call_id}, json=context
    )
    assert response.status_code == 200, response.text


def record(call_id="w-1", tool="registrar_pendencia", status="ok", artifact_id=None):
    return ToolCallRecord(
        tool_call_id=call_id, tool=tool, duration_ms=1, status=status, artifact_id=artifact_id
    )


def attempt_of(conn, run_id, call_id):
    return (
        conn.execute(
            select(physical_tool_attempts).where(
                physical_tool_attempts.c.run_id == run_id,
                physical_tool_attempts.c.tool_call_id == call_id,
            )
        )
        .mappings()
        .one()
    )


def drop_legacy(engine, run_id):
    """Remove o espelho em tool_calls: ele confirmaria sozinho o que o teste isola no físico."""
    with engine.begin() as conn:
        conn.execute(delete(tool_calls).where(tool_calls.c.run_id == run_id))


def check(engine, context, calls, **changes):
    """Executa a validação direta; devolve a ToolFailure ou None quando aceita."""
    ids = [c.artifact_id for c in calls if c.artifact_id is not None]
    changes.setdefault("persisted_artifact_ids", ids)
    report = make_run(context, tool_calls=calls, **changes)
    with engine.connect() as conn:
        row = dict(
            conn.execute(select(runs).where(runs.c.run_id == context["run_id"])).mappings().one()
        )
        try:
            validate_experiment_history(conn, row, report)
        except ToolFailure as failure:
            return failure
    return None


def assert_rejected(failure, status, code, message):
    assert failure is not None, "validação aceitou um histórico adulterado"
    assert (failure.status, failure.error.code, failure.error.message) == (status, code, message)


@pytest.fixture
def written(client, engine, context, corpus):
    artifact_id = write_pendency(client, context, corpus)
    assert check(engine, context, [record(artifact_id=artifact_id)]) is None
    return artifact_id


# --- 1a. filtros do efeito confirmado -------------------------------------------------------


def test_effects_of_another_run_do_not_leak_in_nor_out(client, engine, context, corpus, written):
    other, token = start_run(client, corpus)
    other_artifact = write_pendency(client, other, corpus, token=token, call_id="w-1")
    for run in (context, other):  # o espelho legado confirmaria o artefato sem o efeito fisico
        drop_legacy(engine, run["run_id"])
    # Cada execução reconhece o próprio efeito apesar de existir outro efeito confirmado no banco.
    assert check(engine, context, [record(artifact_id=written)]) is None
    assert check(engine, other, [record(artifact_id=other_artifact)]) is None
    # E não reconhece o artefato da outra, mesmo com o mesmo tool_call_id.
    failure = check(engine, context, [record(artifact_id=other_artifact)])
    assert_rejected(failure, 422, "validation_error", INCONSISTENT)
    failure = check(engine, other, [record(artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", INCONSISTENT)


def test_only_effect_confirmed_phase_counts(client, engine, context, corpus, written):
    drop_legacy(engine, context["run_id"])
    with engine.begin() as conn:
        attempt = attempt_of(conn, context["run_id"], "w-1")["attempt_id"]
        phases = {
            p["phase"]: p
            for p in conn.execute(
                select(physical_tool_phases).where(physical_tool_phases.c.attempt_id == attempt)
            ).mappings()
        }
        assert phases["effect_confirmed"]["artifact_id"] == written
        # O artefato passa a constar apenas em outra fase: não há efeito confirmado.
        conn.execute(
            delete(physical_tool_phases).where(
                physical_tool_phases.c.attempt_id == attempt,
                physical_tool_phases.c.phase == "effect_confirmed",
            )
        )
        conn.execute(
            update(physical_tool_phases)
            .where(
                physical_tool_phases.c.attempt_id == attempt,
                physical_tool_phases.c.phase == "completed",
            )
            .values(artifact_id=written)
        )
    failure = check(engine, context, [record(artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", INCONSISTENT)


# --- 1b. contexto armazenado ----------------------------------------------------------------


@pytest.mark.parametrize("tamper", ["other_run_id", "non_canonical", "missing_field"])
def test_stored_run_context_must_be_canonical_and_match_run(
    client, engine, context, corpus, tamper
):
    run_id = context["run_id"]
    with engine.begin() as conn:
        stored = dict(conn.execute(select(runs.c.context).where(runs.c.run_id == run_id)).scalar())
        if tamper == "other_run_id":  # valido e canonico, mas de outra execucao
            stored["run_id"] = str(uuid4())
        elif tamper == "non_canonical":  # mesmo UUID, forma diferente da serializada
            stored["run_id"] = run_id.upper()
        else:
            del stored["process_id"]
        conn.execute(update(runs).where(runs.c.run_id == run_id).values(context=stored))
    failure = check(engine, context, [])
    assert_rejected(failure, 500, "invalid_response", "Contexto armazenado inconsistente.")


# --- 1c. escrita sem artefato ---------------------------------------------------------------


def test_writer_ok_requires_artifact_but_error_and_readers_do_not(
    client, engine, context, corpus, written
):
    failure = check(engine, context, [record(artifact_id=None)])
    assert_rejected(
        failure,
        422,
        "validation_error",
        "Escrita declarada sem identificação do artefato.",
    )
    # Mesma chamada declarada como erro, sem artefato: não é a regra de escrita.
    assert check(engine, context, [record(status="error")]) is None
    read_call(client, context, "r-1")
    both = [record(artifact_id=written), record("r-1", "consultar_processo")]
    assert check(engine, context, both) is None


# --- 1d. condições de casamento -------------------------------------------------------------


def test_physical_attempt_with_other_tool_does_not_match(client, engine, context, corpus, written):
    drop_legacy(engine, context["run_id"])
    with engine.begin() as conn:
        conn.execute(
            update(physical_tool_attempts)
            .where(physical_tool_attempts.c.run_id == context["run_id"])
            .values(tool="salvar_minuta")
        )
    failure = check(engine, context, [record(artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", UNCONFIRMED)


def test_physical_attempt_with_other_args_hash_does_not_match(
    client, engine, context, corpus, written
):
    drop_legacy(engine, context["run_id"])
    with engine.begin() as conn:
        conn.execute(
            update(physical_tool_attempts)
            .where(physical_tool_attempts.c.run_id == context["run_id"])
            .values(args_sha256=OTHER_HASH)
        )
    failure = check(engine, context, [record(artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", UNCONFIRMED)


def test_physical_attempt_without_status_needs_domain_completion(client, engine, context, corpus):
    read_call(client, context, "r-1")
    assert check(engine, context, [record("r-1", "consultar_processo")]) is None
    drop_legacy(engine, context["run_id"])
    with engine.begin() as conn:
        conn.execute(
            update(physical_tool_attempts)
            .where(physical_tool_attempts.c.run_id == context["run_id"])
            .values(http_status=None)
        )
    failure = check(engine, context, [record("r-1", "consultar_processo")])
    assert_rejected(failure, 422, "validation_error", UNCONFIRMED)
    with engine.begin() as conn:
        conn.execute(
            update(physical_tool_attempts)
            .where(physical_tool_attempts.c.run_id == context["run_id"])
            .values(http_status=500)
        )
    failure = check(engine, context, [record("r-1", "consultar_processo")])
    assert_rejected(failure, 422, "validation_error", UNCONFIRMED)


def test_confirmed_effect_completes_a_call_without_http_status(
    client, engine, context, corpus, written
):
    drop_legacy(engine, context["run_id"])
    with engine.begin() as conn:
        conn.execute(
            update(physical_tool_attempts)
            .where(physical_tool_attempts.c.run_id == context["run_id"])
            .values(http_status=None)
        )
    # Sem status HTTP, só o efeito confirmado no servidor prova a conclusão da escrita.
    assert check(engine, context, [record(artifact_id=written)]) is None


def test_effect_phase_without_artifact_does_not_complete_a_call(client, engine, context, corpus):
    read_call(client, context, "r-1")
    drop_legacy(engine, context["run_id"])
    with engine.begin() as conn:
        attempt = attempt_of(conn, context["run_id"], "r-1")["attempt_id"]
        conn.execute(
            update(physical_tool_attempts)
            .where(physical_tool_attempts.c.attempt_id == attempt)
            .values(http_status=None)
        )
        conn.execute(
            delete(physical_tool_phases).where(physical_tool_phases.c.attempt_id == attempt)
        )
        conn.execute(
            physical_tool_phases.insert().values(
                attempt_id=attempt, phase="effect_confirmed", recorded_at=1.0, artifact_id=None
            )
        )
    # Fase de efeito sem artefato não prova conclusão: sem status, o sucesso não é possível.
    failure = check(engine, context, [record("r-1", "consultar_processo")])
    assert_rejected(failure, 422, "validation_error", UNCONFIRMED)


def test_declared_tool_must_match_logical_binding(client, engine, context, corpus, written):
    failure = check(engine, context, [record(tool="salvar_minuta", artifact_id=written)])
    assert_rejected(
        failure, 422, "validation_error", "Ferramenta declarada incompatível com a chamada."
    )


@pytest.mark.parametrize("field", ["tool", "input_sha256"])
def test_artifact_must_match_declared_tool_and_input_hash(
    client, engine, context, corpus, written, field
):
    value = "salvar_minuta" if field == "tool" else OTHER_HASH
    with engine.begin() as conn:
        conn.execute(
            update(artifacts).where(artifacts.c.artifact_id == written).values(**{field: value})
        )
    failure = check(engine, context, [record(artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", INCONSISTENT)


def test_artifact_of_another_run_is_not_this_runs_artifact(
    client, engine, context, corpus, written
):
    other, _ = start_run(client, corpus)
    with engine.begin() as conn:
        conn.execute(
            update(artifacts)
            .where(artifacts.c.artifact_id == written)
            .values(run_id=other["run_id"])
        )
    failure = check(engine, context, [record(artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", INCONSISTENT)


def legacy_history(engine, context, written, *, http_status, artifact_id):
    """Converte a escrita real num histórico só com tool_calls (pre-0006)."""
    run_id = context["run_id"]
    with engine.begin() as conn:
        attempt = attempt_of(conn, run_id, "w-1")
        conn.execute(
            delete(physical_tool_phases).where(
                physical_tool_phases.c.attempt_id == attempt["attempt_id"]
            )
        )
        conn.execute(
            delete(physical_tool_attempts).where(
                physical_tool_attempts.c.attempt_id == attempt["attempt_id"]
            )
        )
        conn.execute(delete(logical_tool_calls).where(logical_tool_calls.c.run_id == run_id))
        conn.execute(delete(tool_calls).where(tool_calls.c.run_id == run_id))
        conn.execute(
            tool_calls.insert().values(
                run_id=run_id,
                tool_call_id="w-1",
                attempt=1,
                tool="registrar_pendencia",
                started_at=1.0,
                duration_ms=1.0,
                http_status=http_status,
                code=None,
                replayed=False,
                artifact_id=artifact_id,
                args_sha256=attempt["args_sha256"],
            )
        )


def test_legacy_attempt_with_other_args_hash_does_not_match_the_binding(
    client, engine, context, corpus, written
):
    run_id = context["run_id"]
    with engine.begin() as conn:
        attempt = attempt_of(conn, run_id, "w-1")["attempt_id"]
        conn.execute(
            delete(physical_tool_phases).where(physical_tool_phases.c.attempt_id == attempt)
        )
        conn.execute(
            delete(physical_tool_attempts).where(physical_tool_attempts.c.attempt_id == attempt)
        )
        # O vínculo lógico permanece; só o espelho legado diverge no hash dos argumentos.
        conn.execute(
            update(tool_calls).where(tool_calls.c.run_id == run_id).values(args_sha256=OTHER_HASH)
        )
    failure = check(engine, context, [record(artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", UNCONFIRMED)


def test_legacy_call_with_status_200_confirms_its_artifact(
    client, engine, context, corpus, written
):
    legacy_history(engine, context, written, http_status=200, artifact_id=written)
    assert check(engine, context, [record(artifact_id=written)]) is None


def test_legacy_artifact_needs_status_200_to_be_confirmed(client, engine, context, corpus, written):
    legacy_history(engine, context, written, http_status=500, artifact_id=written)
    failure = check(engine, context, [record(status="error", artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", INCONSISTENT)


def test_legacy_status_200_without_artifact_is_not_a_confirmed_artifact(
    client, engine, context, corpus, written
):
    legacy_history(engine, context, written, http_status=200, artifact_id=None)
    failure = check(engine, context, [record(artifact_id=written)])
    assert_rejected(failure, 422, "validation_error", INCONSISTENT)


# --- 1e. conjunto de chamadas declaradas ----------------------------------------------------

INCOMPATIBLE_CALLS = "Chamadas declaradas incompatíveis com o histórico."
INCOMPATIBLE_ARTIFACTS = "Artefatos declarados incompatíveis com as chamadas."


def test_declared_calls_must_equal_the_recorded_history(client, engine, context, corpus, written):
    # Chamada inexistente no histórico, no lugar da registrada.
    failure = check(engine, context, [record("x-1", artifact_id=None, status="error")])
    assert_rejected(failure, 422, "validation_error", INCOMPATIBLE_CALLS)
    # Chamada registrada que o relatório omite.
    failure = check(engine, context, [])
    assert_rejected(failure, 422, "validation_error", INCOMPATIBLE_CALLS)
    # Chamada a mais, além da registrada.
    both = [record(artifact_id=written), record("x-1", status="error")]
    failure = check(engine, context, both)
    assert_rejected(failure, 422, "validation_error", INCOMPATIBLE_CALLS)


def test_persisted_artifacts_must_equal_the_artifacts_claimed_by_the_calls(
    client, engine, context, corpus, written
):
    declared = [record(artifact_id=written)]
    for persisted in ([], [written, str(uuid4())], [str(uuid4())]):
        failure = check(engine, context, declared, persisted_artifact_ids=persisted)
        assert_rejected(failure, 422, "validation_error", INCOMPATIBLE_ARTIFACTS)
    assert check(engine, context, declared, persisted_artifact_ids=[written]) is None


def test_attempt_without_tool_call_id_is_not_a_recorded_call(
    client, engine, context, corpus, written
):
    run_id = context["run_id"]
    with engine.begin() as conn:
        orphan = dict(attempt_of(conn, run_id, "w-1"))
        orphan.update(attempt_id=str(uuid4()), tool_call_id=None)
        conn.execute(physical_tool_attempts.insert().values(**orphan))
    # A tentativa sem identificador não é chamada: o histórico continua só com "w-1".
    assert check(engine, context, [record(artifact_id=written)]) is None


def test_a_call_known_to_only_one_source_is_still_recorded(
    client, engine, context, corpus, written
):
    # Só o registro físico: sem vínculo lógico nem espelho legado, a chamada ainda existe.
    run_id = context["run_id"]
    drop_legacy(engine, run_id)
    with engine.begin() as conn:
        conn.execute(delete(logical_tool_calls).where(logical_tool_calls.c.run_id == run_id))
    assert check(engine, context, [record(artifact_id=written)]) is None


def test_a_call_with_only_a_logical_binding_is_still_recorded(
    client, engine, context, corpus, written
):
    # Só o vínculo lógico (a chamada foi declarada e não chegou a ser tentada).
    legacy_history(engine, context, written, http_status=200, artifact_id=written)
    with engine.begin() as conn:
        conn.execute(delete(tool_calls).where(tool_calls.c.run_id == context["run_id"]))
        conn.execute(
            logical_tool_calls.insert().values(
                run_id=context["run_id"],
                tool_call_id="w-1",
                tool="registrar_pendencia",
                args_sha256=OTHER_HASH,
            )
        )
    assert check(engine, context, [record(status="error")]) is None


# --- 2. http_boundary -----------------------------------------------------------------------


def run_boundary(chunks, *, headers=(), path="/a0/body", more_body_key=True):
    seen = []

    async def endpoint(scope, receive, send):
        message = await receive()
        seen.append(message)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    async def exercise():
        messages = [
            {"type": "http.request", "body": chunk, "more_body": i < len(chunks) - 1}
            for i, chunk in enumerate(chunks)
        ]
        if not more_body_key:
            for message in messages:
                del message["more_body"]

        async def receive():
            assert messages, "o limite não deveria exigir mais mensagens"
            return messages.pop(0)

        sent = []

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "path": path, "headers": list(headers)}
        await HTTPBoundary(endpoint)(scope, receive, send)
        return sent

    return asyncio.run(exercise()), seen


def test_body_of_exactly_one_mib_is_accepted_and_one_more_byte_is_not():
    sent, seen = run_boundary([b"x" * ONE_MIB])
    assert sent[0]["status"] == 200 and seen[0]["body"] == b"x" * ONE_MIB
    sent, seen = run_boundary([b"x" * ONE_MIB, b"x"])
    assert sent[0]["status"] == 413 and not seen
    sent, seen = run_boundary([b"x" * (ONE_MIB + 1)])
    assert sent[0]["status"] == 413 and not seen


def test_declared_length_boundary_is_exact():
    # Content-Length igual ao limite passa a verificação prévia; um a mais é recusado sem ler.
    sent, _ = run_boundary([b""], headers=[(b"content-length", str(ONE_MIB).encode())])
    assert sent[0]["status"] == 200
    sent, seen = run_boundary([], headers=[(b"content-length", str(ONE_MIB + 1).encode())])
    assert sent[0]["status"] == 413 and not seen


def test_authorization_header_makes_public_paths_no_store():
    sent, _ = run_boundary([b""], path="/health")
    assert (b"cache-control", b"no-store") not in sent[0]["headers"]
    sent, _ = run_boundary([b""], path="/health", headers=[(b"authorization", b"Bearer synthetic")])
    assert (b"cache-control", b"no-store") in sent[0]["headers"]
    sent, _ = run_boundary([b""], path="/privada")
    assert (b"cache-control", b"no-store") in sent[0]["headers"]


def test_message_without_more_body_ends_the_read():
    # Sem a chave more_body o corpo está completo; ler de novo esgotaria o receive do teste.
    sent, seen = run_boundary([b"abc"], more_body_key=False)
    assert sent[0]["status"] == 200 and seen[0]["body"] == b"abc"


# --- 3. artifact_integrity ------------------------------------------------------------------


def test_validate_artifact_rejects_unexpected_tool_even_with_stored_artifact(
    client, engine, context, corpus, written
):
    with engine.connect() as conn:
        stored = dict(
            conn.execute(select(artifacts).where(artifacts.c.artifact_id == written))
            .mappings()
            .one()
        )
    trusted = ToolContext.model_validate(context)
    assert validate_artifact(stored, expected_tool="registrar_pendencia", expected_context=trusted)
    with pytest.raises(ToolFailure) as error:
        validate_artifact(stored, expected_tool="ler_documento", expected_context=trusted)
    assert error.value.status == 500 and error.value.error.code == "invalid_response"
    # Artefato bem formado para outra ferramenta (sem idempotency_key): só a guarda inicial barra.
    foreign = {**stored, "tool": "consultar_processo", "payload": dict(context)}
    with pytest.raises(ToolFailure) as error:
        validate_artifact(foreign, expected_tool="consultar_processo", expected_context=trusted)
    assert error.value.status == 500 and error.value.error.code == "invalid_response"
    with pytest.raises(ToolFailure) as error:
        validate_artifact(None, expected_tool="registrar_pendencia", expected_context=trusted)
    assert error.value.status == 500
