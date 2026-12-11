"""
El adaptador de lo pendiente en las competiciones (ADR-063): el total, el correo solo si
está verificado, y los avisos de lo contado por el tipo y el origen con que se publican.
"""

from unittest.mock import AsyncMock

import pytest

from src.modules.competition.application.dto.pending_actions_dto import (
    MyPendingActionsCountDTO,
)
from src.modules.social.domain.value_objects.activity_event_type import ActivityEventType
from src.modules.social.infrastructure.adapters.competition_pending_actions_adapter import (
    CompetitionPendingActionsAdapter,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


async def test_adapter_maps_counted_items_to_their_activity_notices():
    """
    Given: Dos invitaciones contadas (i1, i2), una plaza (franja r1), una competición sin
           actualizar como organizador (c1) y otra como jugador (c2)
    When: El adaptador cuenta
    Then: El total, y los avisos: las invitaciones por su id (los dos tipos de aviso), la
          plaza por su franja y los hándicaps por la competición con el tipo de cada lado
    """
    caso = AsyncMock()
    caso.execute.return_value = MyPendingActionsCountDTO(
        invitations=2,
        assigned_places=1,
        handicaps_not_updated=2,
        invitation_ids=["i1", "i2"],
        assigned_place_round_ids=["r1"],
        handicaps_competition_ids_as_organizer=["c1"],
        handicaps_competition_ids_as_player=["c2"],
    )

    r = await CompetitionPendingActionsAdapter(caso).count(UserId.generate(), "a@b.com", True)

    assert r.total == 5
    assert r.notices == frozenset(
        {
            (ActivityEventType.INVITED_TO_TOURNAMENT, "i1"),
            (ActivityEventType.INVITATION_ACCEPTABLE_AGAIN, "i1"),
            (ActivityEventType.INVITED_TO_TOURNAMENT, "i2"),
            (ActivityEventType.INVITATION_ACCEPTABLE_AGAIN, "i2"),
            (ActivityEventType.PLACE_FROM_WAITING_LIST, "r1"),
            (ActivityEventType.HANDICAPS_NOT_UPDATED, "c1"),
            (ActivityEventType.RFEG_HANDICAP_NOT_FOUND, "c2"),
        }
    )
    assert caso.execute.await_args.args[0].verified_email == "a@b.com"


async def test_adapter_drops_unverified_email():
    """Given: Un correo sin verificar / When: cuenta / Then: no se pasa (F-07)."""
    caso = AsyncMock()
    caso.execute.return_value = MyPendingActionsCountDTO()

    await CompetitionPendingActionsAdapter(caso).count(UserId.generate(), "a@b.com", False)

    assert caso.execute.await_args.args[0].verified_email is None
