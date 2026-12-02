"""
Apartar a los jugadores de un partido antes de guardarlo (ADR-059): se bloquean sus
cuentas en el repositorio de usuarios y en la misma transacción. Solo se emparejan las
activas y sin anonimizar (2 dic 2026).

| Caso | Situación                              | Resultado                                |
|------|----------------------------------------|------------------------------------------|
| J1   | todos existen y están activos          | nada que decir                           |
| J2   | uno está desactivado por el admin      | PlayerNoLongerAvailableError con su id   |
| J3   | uno no existe                          | PlayerNoLongerAvailableError con su id   |
| J4   | uno está borrado (anonimizado)         | PlayerNoLongerAvailableError con su id   |
"""

from unittest.mock import AsyncMock

import pytest

from src.modules.competition.application.exceptions import PlayerNoLongerAvailableError
from src.modules.competition.application.services.jugadores_apartados import (
    aparta_a_los_jugadores,
)
from src.modules.competition.domain.value_objects.match_player import MatchPlayer
from src.modules.golf_course.domain.value_objects.tee_color import TeeColor
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.value_objects.user_id import UserId
from src.modules.user.infrastructure.persistence.in_memory.in_memory_user_repository import (
    InMemoryUserRepository,
)
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.value_objects.gender import Gender

pytestmark = pytest.mark.asyncio


def _jugador(user_id: UserId) -> MatchPlayer:
    return MatchPlayer.create(
        user_id=user_id,
        playing_handicap=0,
        tee_color=TeeColor.YELLOW,
        strokes_received=[],
        tee_gender=Gender.MALE,
    )


async def _cuenta(repo: InMemoryUserRepository, nombre: str) -> User:
    user = User.create(
        first_name=nombre,
        last_name="Prueba",
        email_str=f"{nombre.lower()}@example.com",
        plain_password="SecureP@ssw0rd123",
    )
    await repo.save(user)
    return user


async def test_apartar_con_todos_existiendo_no_dice_nada():
    """Given: dos cuentas que existen / When: se apartan / Then: sin error, y se bloquean."""
    repo = InMemoryUserRepository()
    ana, luis = await _cuenta(repo, "Ana"), await _cuenta(repo, "Luis")
    espia = AsyncMock(side_effect=repo.lock_for_pairing)
    repo.lock_for_pairing = espia

    await aparta_a_los_jugadores(repo, [_jugador(ana.id)], [_jugador(luis.id)])

    espia.assert_awaited_once_with({ana.id, luis.id})


@pytest.mark.parametrize("como", ["desactivado", "anonimizado"])
async def test_apartar_a_un_jugador_inactivo_da_conflicto_con_su_id(como):
    """
    Given: un jugador desactivado por el administrador, o con la cuenta borrada
           (anonimizada), y otro activo
    When: se aparta para un partido
    Then: PlayerNoLongerAvailableError con el id del inactivo: no vuelve a emparejarse
    """
    repo = InMemoryUserRepository()
    ana, luis = await _cuenta(repo, "Ana"), await _cuenta(repo, "Luis")
    if como == "desactivado":
        luis.deactivate()
    else:
        luis.anonimiza(ahora_utc_sin_zona())

    with pytest.raises(PlayerNoLongerAvailableError) as rechazo:
        await aparta_a_los_jugadores(repo, [_jugador(ana.id)], [_jugador(luis.id)])

    assert rechazo.value.missing_user_ids == [luis.id]


async def test_apartar_a_un_jugador_borrado_da_conflicto_y_apunta_su_id(caplog):
    """
    Given: un jugador cuya cuenta ya no existe
    When: se aparta para un partido
    Then: PlayerNoLongerAvailableError con su id en `missing_user_ids` y un mensaje fijo;
          el id queda en el log del servidor (solo el id)
    """
    repo = InMemoryUserRepository()
    ana = await _cuenta(repo, "Ana")
    borrado = UserId.generate()

    with pytest.raises(PlayerNoLongerAvailableError) as error:
        await aparta_a_los_jugadores(repo, [_jugador(ana.id)], [_jugador(borrado)])

    assert error.value.missing_user_ids == [borrado]
    # El mensaje (el `detail` del 409) es fijo: los ids van aparte, y al log
    assert str(borrado) not in str(error.value)
    assert any(str(borrado) in r.getMessage() for r in caplog.records)
