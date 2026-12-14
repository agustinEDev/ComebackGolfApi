"""
Los bloqueos vistos desde los enlaces (ADR-066): uno en cualquier sentido cuenta.

| Caso | Relación entre los dos          | Resultado |
|------|---------------------------------|-----------|
| B1   | Ninguna                         | False     |
| B2   | Solicitud de amistad pendiente  | False     |
| B3   | Uno bloqueó al otro             | True, se pregunte en el orden que sea |
"""

import pytest

from src.modules.invite_link.infrastructure.adapters.bloqueos_adapter import (
    BloqueosDeLosEnlacesAdapter,
)
from src.modules.social.domain.entities.friendship import Friendship
from src.modules.social.domain.value_objects.friendship_id import FriendshipId
from src.modules.social.infrastructure.persistence.in_memory.in_memory_social_unit_of_work import (
    InMemorySocialUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


async def _con(relacion: Friendship | None) -> InMemorySocialUnitOfWork:
    uow = InMemorySocialUnitOfWork()
    if relacion is not None:
        async with uow:
            await uow.friendships.add(relacion)
    return uow


async def test_no_relation_is_not_a_block():
    """Given: dos desconocidos When: se pregunta Then: no hay bloqueo"""
    ana, bea = UserId.generate(), UserId.generate()

    assert not await BloqueosDeLosEnlacesAdapter(await _con(None)).hay_bloqueo(ana, [bea])


async def test_pending_request_is_not_a_block():
    """Given: una solicitud pendiente When: se pregunta Then: no hay bloqueo"""
    ana, bea = UserId.generate(), UserId.generate()
    uow = await _con(Friendship.create(FriendshipId.generate(), ana, bea))

    assert not await BloqueosDeLosEnlacesAdapter(uow).hay_bloqueo(ana, [bea])


async def test_block_counts_in_both_orders():
    """
    Given: Ana bloqueó a Bea
    When: se pregunta por los dos, en un orden y en el otro
    Then: hay bloqueo
    """
    ana, bea = UserId.generate(), UserId.generate()
    uow = await _con(Friendship.create_blocked(FriendshipId.generate(), ana, bea))
    bloqueos = BloqueosDeLosEnlacesAdapter(uow)

    assert await bloqueos.hay_bloqueo(ana, [bea])
    assert await bloqueos.hay_bloqueo(bea, [UserId.generate(), ana])
