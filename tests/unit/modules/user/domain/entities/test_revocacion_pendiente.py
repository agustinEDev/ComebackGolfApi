"""La cola de revocaciones de Apple (ADR-060): un token cifrado con sus intentos."""

from datetime import datetime, timedelta

import pytest

from src.modules.user.domain.entities.revocacion_pendiente import (
    ESPERA_DEL_INTENTO_INMEDIATO,
    MAXIMO_DE_INTENTOS,
    RevocacionPendiente,
)


def test_encola_with_token_and_client_starts_without_attempts():
    """
    Given: Un token cifrado y su client id
    When: Se encola
    Then: Cero intentos, sin error previo y con su fecha
    """
    revocacion = RevocacionPendiente.encola("k.cifrado", "com.comebackgolf.signin")

    assert revocacion.token_cifrado == "k.cifrado"
    assert revocacion.client_id == "com.comebackgolf.signin"
    assert revocacion.attempts == 0
    assert revocacion.last_error_at is None
    assert isinstance(revocacion.created_at, datetime)


@pytest.mark.parametrize(("token", "client_id"), [("", "c"), ("t", "")])
def test_encola_without_token_or_client_raises(token, client_id):
    """
    Given: Un token o un client id vacíos
    When: Se encola
    Then: ValueError: una revocación sin ellos no se puede hacer nunca
    """
    with pytest.raises(ValueError):
        RevocacionPendiente.encola(token, client_id)


def test_anota_un_fallo_twice_counts_two_and_keeps_the_last_time():
    """
    Given: Una revocación encolada
    When: Falla dos veces
    Then: Dos intentos, y la hora del último
    """
    revocacion = RevocacionPendiente.encola("k.cifrado", "c.d")
    primero, segundo = datetime(2026, 12, 2, 10), datetime(2026, 12, 2, 11)

    revocacion.anota_un_fallo(primero)
    revocacion.anota_un_fallo(segundo)

    assert revocacion.attempts == 2
    assert revocacion.last_error_at == segundo


def test_repr_with_token_does_not_show_it():
    """
    Given: Una revocación encolada
    When: Se pasa a texto
    Then: Ni el token cifrado ni el client id
    """
    revocacion = RevocacionPendiente.encola("k.secreto", "com.x.y")

    assert "secreto" not in repr(revocacion)


# Reintentos (ADR-060, PR 7a). Tabla de casos:
#   intento fallido n | espera hasta el siguiente
#   1                 | 1 minuto
#   2                 | 5 minutos
#   3                 | 30 minutos
#   4                 | 2 horas
#   5 y siguientes    | 12 horas
#   20                | agotada: no se vuelve a intentar (queda la fila, error a Sentry)


@pytest.mark.parametrize(
    ("fallos", "espera"),
    [
        (1, timedelta(minutes=1)),
        (2, timedelta(minutes=5)),
        (3, timedelta(minutes=30)),
        (4, timedelta(hours=2)),
        (5, timedelta(hours=12)),
        (19, timedelta(hours=12)),
    ],
)
def test_anota_un_fallo_sets_the_next_attempt_by_backoff(fallos, espera):
    """
    Given: Una revocación que falla n veces
    When: Se apunta el último fallo
    Then: El siguiente intento, a su espera desde ese fallo
    """
    revocacion = RevocacionPendiente.encola("k.cifrado", "c.d")
    cuando = datetime(2026, 12, 3, 10)
    for _ in range(fallos):
        revocacion.anota_un_fallo(cuando)

    assert revocacion.next_attempt_at == cuando + espera
    assert revocacion.agotada is False


def test_a_new_revocation_waits_two_minutes_for_the_immediate_attempt():
    """
    Given: Una revocación recién encolada a las 10:00
    When: Se mira si toca para el reintento
    Then: No hasta las 10:02: mientras, solo la intenta quien la encoló (al momento)
    """
    creada = datetime(2026, 12, 3, 10)
    revocacion = RevocacionPendiente.encola("k.cifrado", "c.d", ahora=creada)

    assert revocacion.next_attempt_at == creada + ESPERA_DEL_INTENTO_INMEDIATO
    assert timedelta(minutes=2) == ESPERA_DEL_INTENTO_INMEDIATO
    assert revocacion.toca(datetime(2026, 12, 3, 10, 1, 59)) is False
    assert revocacion.toca(datetime(2026, 12, 3, 10, 2)) is True


def test_reclamada_waits_until_its_lease_ends():
    """
    Given: Una revocación que el reintento reclama hasta las 10:05
    When: Se mira si toca a las 10:04 y a las 10:05
    Then: Aún no (otra vuelta no la toma), y ya sí si nadie la resolvió
    """
    revocacion = RevocacionPendiente.encola("k.cifrado", "c.d", ahora=datetime(2026, 12, 3, 9))

    revocacion.reclamada_hasta(datetime(2026, 12, 3, 10, 5))

    assert revocacion.toca(datetime(2026, 12, 3, 10, 4)) is False
    assert revocacion.toca(datetime(2026, 12, 3, 10, 5)) is True


def test_toca_only_after_its_wait():
    """
    Given: Un fallo a las 10:00 (espera de un minuto)
    When: Se mira a las 10:00:59 y a las 10:01
    Then: Aún no, y ya sí
    """
    revocacion = RevocacionPendiente.encola("k.cifrado", "c.d")
    revocacion.anota_un_fallo(datetime(2026, 12, 3, 10))

    assert revocacion.toca(datetime(2026, 12, 3, 10, 0, 59)) is False
    assert revocacion.toca(datetime(2026, 12, 3, 10, 1)) is True


def test_after_the_last_attempt_it_is_exhausted_and_never_due():
    """
    Given: Una revocación con MAXIMO_DE_INTENTOS fallos
    When: Se mira
    Then: Agotada, y no toca nunca
    """
    revocacion = RevocacionPendiente.encola("k.cifrado", "c.d")
    for _ in range(MAXIMO_DE_INTENTOS):
        revocacion.anota_un_fallo(datetime(2026, 12, 3))

    assert revocacion.agotada is True
    assert revocacion.toca(datetime(2027, 1, 1)) is False
