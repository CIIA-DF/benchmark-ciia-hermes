"""Recuo do polling de eventos SSE."""

from services.backend.streaming import POLL_MAX_SECONDS, POLL_MIN_SECONDS, next_poll_delay


def test_com_itens_volta_ao_minimo():
    assert next_poll_delay(0.8, True) == POLL_MIN_SECONDS


def test_sem_itens_dobra():
    assert next_poll_delay(0.2, False) == 0.4


def test_teto_no_maximo():
    assert next_poll_delay(0.8, False) == POLL_MAX_SECONDS
    assert next_poll_delay(POLL_MAX_SECONDS, False) == POLL_MAX_SECONDS


def test_sequencia_vazia_e_retorno_ao_minimo():
    delay = POLL_MIN_SECONDS
    seen = []
    for _ in range(5):
        delay = next_poll_delay(delay, False)
        seen.append(delay)
    assert seen == [0.4, 0.8, 1.0, 1.0, 1.0]
    assert next_poll_delay(delay, True) == POLL_MIN_SECONDS


def test_entrada_abaixo_do_minimo_nao_cai():
    assert next_poll_delay(0.0, False) == POLL_MIN_SECONDS
    assert next_poll_delay(0.05, False) == POLL_MIN_SECONDS
