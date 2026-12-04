"""A7: heartbeat presence and lease have one authorized transactional outcome."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text, update
from sqlalchemy.exc import SQLAlchemyError

from services.backend.app import create_app
from services.backend.auth import authenticate
from services.backend.schema import principals, runs
from services.backend.storage import make_engine
from tests.backend import test_a5
from tests.backend.test_a5 import row, snapshot, terminal_events
from tests.backend.test_a6 import presence
from tests.backend.test_execution import claim, conversation, finish, send


@pytest.fixture
def clock(monkeypatch):
    return test_a5.clock.__wrapped__(monkeypatch)


def start(client, corpus):
    send(client, conversation(client, corpus))
    return claim(client)


def test_heartbeat_refreshes_lease_and_presence_together(client, corpus, engine, clock):
    run, headers = start(client, corpus)
    before = row(engine, run["run_id"])
    clock.now += 5
    response = client.post(f"/runs/{run['run_id']}/heartbeat", headers=headers)
    assert response.status_code == 200 and response.json() == {"status": "running"}
    assert response.headers["cache-control"] == "no-store"
    after = row(engine, run["run_id"])
    assert after["lease_until"] == before["lease_until"] + 5
    observed = presence(client, engine)
    assert observed["source"] == "heartbeat" and observed["observed_at"] == clock.now
    assert after["event_sequence"] == before["event_sequence"]


@pytest.mark.parametrize("change", ["executor", "role", "token_sha256"])
def test_stale_identity_cannot_refresh_lease_or_presence(
    client, corpus, engine, clock, monkeypatch, change
):
    run, headers = start(client, corpus)
    actor = authenticate(engine, headers["Authorization"])
    before = row(engine, run["run_id"])
    old_presence = dict(presence(client, engine))
    clock.now += 5
    with engine.begin() as conn:
        conn.execute(
            update(principals)
            .where(principals.c.principal_id == actor["principal_id"])
            .values(
                **{
                    change: {
                        "executor": "hermes",
                        "role": "operator",
                        "token_sha256": f"revoked-{uuid4().hex}",
                    }[change]
                }
            )
        )
    monkeypatch.setattr("services.backend.app.authenticate", lambda *_: actor)
    response = client.post(f"/runs/{run['run_id']}/heartbeat", headers=headers)
    assert response.status_code == 403 and response.json()["code"] == "forbidden"
    assert row(engine, run["run_id"])["lease_until"] == before["lease_until"]
    # Read with the original worker ID: the credential itself may have been revoked.
    from sqlalchemy import select

    from services.backend.schema import worker_presence

    with engine.connect() as conn:
        assert (
            dict(
                conn.execute(
                    select(worker_presence).where(
                        worker_presence.c.principal_id == old_presence["principal_id"]
                    )
                )
                .mappings()
                .one()
            )
            == old_presence
        )


def test_invalid_lease_does_not_refresh_presence(client, corpus, engine, clock):
    run, headers = start(client, corpus)
    previous = dict(presence(client, engine))
    before = row(engine, run["run_id"])
    clock.now += 1
    for token in ("", "wrong"):
        response = client.post(
            f"/runs/{run['run_id']}/heartbeat", headers={**headers, "X-Run-Token": token}
        )
        assert response.status_code == 403
    assert dict(presence(client, engine)) == previous
    assert row(engine, run["run_id"])["lease_until"] == before["lease_until"]


def test_sql_failure_rolls_back_presence_and_lease(client, corpus, engine, clock):
    run, headers = start(client, corpus)
    previous = dict(presence(client, engine))
    before = row(engine, run["run_id"])
    clock.now += 2

    def unavailable(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("UPDATE runs SET lease_until"):
            raise SQLAlchemyError("PRIVATE-A7 lease update")

    event.listen(engine, "before_cursor_execute", unavailable)
    try:
        response = client.post(f"/runs/{run['run_id']}/heartbeat", headers=headers)
    finally:
        event.remove(engine, "before_cursor_execute", unavailable)
    assert response.status_code == 503 and "PRIVATE-A7" not in response.text
    assert dict(presence(client, engine)) == previous
    assert row(engine, run["run_id"])["lease_until"] == before["lease_until"]


@pytest.mark.parametrize("boundary", ["lease", "budget"])
def test_deadline_crossed_during_profile_lock_rolls_back(
    client, corpus, engine, clock, monkeypatch, boundary
):
    run, headers = start(client, corpus)
    rid = run["run_id"]
    initial = row(engine, rid)
    if boundary == "budget":
        clock.now = initial["started_at"] + 299.5
        with engine.begin() as conn:
            conn.execute(
                update(runs).where(runs.c.run_id == rid).values(lease_until=clock.now + 30)
            )
    else:
        clock.now = initial["lease_until"] - 0.5
    before = row(engine, rid)
    previous = dict(presence(client, engine))
    service = client.app.state.execution
    observe = service.observe_worker

    def delayed(*args, **kwargs):
        clock.now += 0.5
        return observe(*args, **kwargs)

    monkeypatch.setattr(service, "observe_worker", delayed)
    response = client.post(f"/runs/{rid}/heartbeat", headers=headers)
    assert response.status_code == 409 and response.json()["code"] == "conflict"
    assert row(engine, rid)["lease_until"] == before["lease_until"]
    assert dict(presence(client, engine)) == previous


@pytest.mark.parametrize("boundary", ["lease", "budget"])
def test_deadline_crossed_while_waiting_for_real_profile_lock(
    client, corpus, engine, clock, boundary
):
    """PostgreSQL: espera real pela trava do perfil (observe_worker) e revalidação do prazo.

    Uma conexão separada segura ``SELECT ... FOR UPDATE`` na linha do worker em ``principals``
    (a mesma trava de ``ExecutionService.observe_worker``). O heartbeat bloqueia nela; o prazo
    cruza (relógio injetado) durante a espera e, ao liberar a trava, deve haver 409 e rollback.
    """
    if engine.dialect.name != "postgresql":
        pytest.skip("espera real por trava de linha exige PostgreSQL (SQLite serializa a escrita)")
    run, headers = start(client, corpus)
    rid = run["run_id"]
    initial = row(engine, rid)
    if boundary == "budget":
        clock.now = initial["started_at"] + 299.5
        with engine.begin() as conn:
            conn.execute(
                update(runs).where(runs.c.run_id == rid).values(lease_until=clock.now + 30)
            )
    else:
        clock.now = initial["lease_until"] - 0.5
    before = row(engine, rid)
    previous = dict(presence(client, engine))
    principal_id = authenticate(engine, headers["Authorization"])["principal_id"]

    locked, release = Event(), Event()
    holder_result = {}

    def hold_profile_lock():
        # Conexão própria: a trava só some no commit/rollback desta transação.
        try:
            with engine.connect() as conn:
                conn.begin()
                # Rede de segurança: se o teste travar, a sessão aborta sozinha.
                conn.execute(text("SET LOCAL lock_timeout = '8s'"))
                holder_result["pid"] = conn.execute(text("SELECT pg_backend_pid()")).scalar_one()
                conn.execute(
                    select(principals.c.principal_id)
                    .where(principals.c.principal_id == principal_id)
                    .with_for_update()
                ).one()
                locked.set()
                release.wait(timeout=10)
                conn.rollback()
        except Exception as exc:  # pragma: no cover - só em falha de infraestrutura
            holder_result["error"] = exc
        finally:
            locked.set()

    def waiting_backends():
        with engine.connect() as conn:
            return conn.execute(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE wait_event_type = 'Lock' AND pid <> :pid "
                    "AND query ILIKE '%FOR UPDATE%' AND query ILIKE '%principals%'"
                ),
                {"pid": holder_result["pid"]},
            ).scalar_one()

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(hold_profile_lock)
        assert locked.wait(timeout=10) and "error" not in holder_result, holder_result
        beat = pool.submit(client.post, f"/runs/{rid}/heartbeat", headers=headers)
        try:
            # Prova a espera real: um backend aparece bloqueado em Lock antes da liberação.
            deadline = time.monotonic() + 8
            waiting = 0
            while time.monotonic() < deadline and not waiting and not beat.done():
                waiting = waiting_backends()
                if not waiting:
                    time.sleep(0.05)
            assert waiting >= 1, "heartbeat não ficou aguardando a trava do perfil"
            assert not beat.done(), "heartbeat terminou sem esperar a trava"
            # O prazo vence enquanto a requisição espera pela trava.
            clock.now += 0.5
        finally:
            release.set()
        response = beat.result(timeout=10)
        holder.result(timeout=10)
    assert response.status_code == 409 and response.json()["code"] == "conflict"
    assert row(engine, rid)["lease_until"] == before["lease_until"]
    assert dict(presence(client, engine)) == previous


@pytest.mark.parametrize("opponent", ["expiry", "finish"])
def test_heartbeat_races_do_not_resurrect_terminal_run(client, corpus, engine, clock, opponent):
    run, headers = start(client, corpus)
    rid = run["run_id"]
    old_presence = dict(presence(client, engine))
    if opponent == "expiry":
        clock.now = row(engine, rid)["lease_until"]
    else:
        clock.now += 1
    with TestClient(create_app(make_engine(engine.url))) as second:
        barrier = Barrier(2)

        def operate(index):
            barrier.wait(timeout=10)
            if index == 0:
                return client.post(f"/runs/{rid}/heartbeat", headers=headers)
            if opponent == "expiry":
                return second.get(f"/runs/{rid}", headers=client.operator_headers)
            return finish(second, run, headers)

        with ThreadPoolExecutor(max_workers=2) as pool:
            responses = list(pool.map(operate, range(2)))
    assert responses[1].status_code == 200, responses[1].text
    assert responses[0].status_code in ({409} if opponent == "expiry" else {200, 409})
    assert snapshot(client, rid).json()["status"] == (
        "timed_out" if opponent == "expiry" else "succeeded"
    )
    assert len(terminal_events(engine, rid)) == 1
    before = row(engine, rid)["lease_until"]
    observed = dict(presence(client, engine))
    assert client.post(f"/runs/{rid}/heartbeat", headers=headers).status_code == 409
    assert row(engine, rid)["lease_until"] == before
    assert dict(presence(client, engine)) == observed
    if opponent == "expiry":
        assert observed == old_presence
