"""
Al borrar una partida sin empezar del asistente, el creador deja de tener los avisos de que
alguien ocupó un hueco con su enlace (ADR-067, 15 dic 2026).

| Caso | Situación                                          | Resultado                              |
|------|----------------------------------------------------|----------------------------------------|
| F1   | Juan y Bea ocuparon huecos de la partida (Bea ya   | Se borran los dos de esa partida, sigan|
|      | no está); Juan, además, uno de otra                | o no; el de la otra, intacto           |
"""

from uuid import uuid4

import pytest

from src.modules.social.application.dto.forget_slot_claims_dto import ForgetSlotClaimsRequestDTO
from src.modules.social.application.dto.invite_link_joined_dto import (
    PublishInviteLinkJoinedRequestDTO,
)
from src.modules.social.application.use_cases.forget_slot_claims_use_case import (
    ForgetSlotClaimsUseCase,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from tests.unit.modules.social.application.use_cases.test_publish_invite_link_joined_use_case import (
    BEA,
    CREADOR,
    JUAN,
    _Buzon,
    _caso,
)

pytestmark = pytest.mark.asyncio


def _ocupo(partida, jugador):
    return PublishInviteLinkJoinedRequestDTO(
        creator_id=CREADOR.value,
        player_id=jugador.value,
        target_kind="QUICK_MATCH",
        target_id=partida,
        course_name="La Reserva",
        slot_name="Juan Pérez",
    )


async def test_forget_slot_claims_only_of_that_match():
    """
    F1. Given los avisos al creador de que Juan y Bea ocuparon huecos de una partida, y Juan
        uno de otra
    When: se olvidan los de la primera (se borra sin empezar)
    Then: se van los dos de esa partida; el de la otra se queda
    """
    social, buzon = InMemorySocialUnitOfWork(), _Buzon()
    borrada, otra = uuid4(), uuid4()
    for partida, jugador in ((borrada, JUAN), (borrada, BEA), (otra, JUAN)):
        await _caso(social, buzon).execute(_ocupo(partida, jugador))

    async with social:
        # Sin decir quiénes: también el de quien ya no está en la partida (Bea)
        borrados = await ForgetSlotClaimsUseCase(social).execute(
            ForgetSlotClaimsRequestDTO(quick_match_id=borrada)
        )

    quedan = [
        e.payload["quick_match_id"]
        for e in social.activity_events._events
        if e.type is ActivityEventType.INVITE_LINK_SLOT_CLAIMED
    ]
    assert borrados.forgotten == 2
    assert quedan == [str(otra)]
