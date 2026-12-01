"""
Un jugador del emparejamiento que ya no existe, como motivo de la sesión (ADR-059).

Al abrir los sobres nadie está mirando: lo que falla se apunta en la sesión. Que un
jugador borrara su cuenta mientras se emparejaba tiene su propio motivo, no UNEXPECTED,
para que la pantalla diga «un jugador ya no está: generad otra vez».
"""

from datetime import datetime

from src.modules.competition.application.exceptions import PlayerNoLongerAvailableError
from src.modules.competition.application.services.bloqueos_al_generar import bloqueo_por
from src.modules.competition.domain.value_objects.match_generation_block import (
    PLAYER_NO_LONGER_AVAILABLE,
)
from src.modules.user.domain.value_objects.user_id import UserId

AHORA = datetime(2026, 12, 2, 10, 0)


def test_traducir_un_jugador_que_ya_no_esta_da_su_propio_motivo():
    """
    Given: El fallo de generar porque un jugador borró su cuenta a la vez
    When: Se traduce al motivo de la sesión
    Then: PLAYER_NO_LONGER_AVAILABLE, con su hora y sin jugadores (ya no hay nombre)
    """
    motivo = bloqueo_por(PlayerNoLongerAvailableError([UserId.generate()]), AHORA)

    assert motivo is not None
    assert motivo.reason == PLAYER_NO_LONGER_AVAILABLE == "PLAYER_NO_LONGER_AVAILABLE"
    assert motivo.at == AHORA
    assert motivo.players == ()


def test_el_error_de_un_jugador_que_ya_no_esta_no_lleva_ids_en_el_mensaje():
    """
    Given: Un jugador que ya no existe
    When: Se crea el error (su mensaje es el `detail` del 409)
    Then: El mensaje es fijo, sin ids; los ids van aparte, en `missing_user_ids`
    """
    falta = UserId.generate()

    error = PlayerNoLongerAvailableError([falta])

    assert str(falta) not in str(error)
    assert error.missing_user_ids == [falta]
