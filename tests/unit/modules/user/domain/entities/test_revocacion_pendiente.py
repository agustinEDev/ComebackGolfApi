"""La cola de revocaciones de Apple (ADR-060): un token cifrado con sus intentos."""

from datetime import datetime

import pytest

from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente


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
