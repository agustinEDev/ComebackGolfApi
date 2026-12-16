"""
La unidad de trabajo de enlaces en memoria deshace como una transacción, también anidada
(ADR-067): una pila de instantáneas.

| Caso | Situación                                        | Resultado                              |
|------|--------------------------------------------------|----------------------------------------|
| U1   | La de dentro falla y la de fuera sigue           | Se deshace solo lo de dentro           |
| U2   | La de dentro sale bien y la de fuera falla       | Se deshace todo, hasta lo de antes     |
"""

from datetime import datetime
from uuid import uuid4

import pytest

from src.modules.invite_link.domain.entities.invite_link import InviteLink
from src.modules.invite_link.domain.value_objects.invite_target_kind import InviteTargetKind
from src.modules.invite_link.infrastructure.persistence.in_memory.in_memory_invite_link_unit_of_work import (
    InMemoryInviteLinkUnitOfWork,
)
from src.modules.user.domain.value_objects.user_id import UserId

pytestmark = pytest.mark.asyncio


def _enlace() -> InviteLink:
    return InviteLink.create(
        InviteTargetKind.COMPETITION, uuid4(), UserId.generate(), datetime(2026, 12, 15)
    )


async def _ids(uow) -> set:
    return set(uow.invite_links._links)


async def test_inner_failure_undoes_only_the_inner_work():
    """U1"""
    uow = InMemoryInviteLinkUnitOfWork()
    fuera, dentro = _enlace(), _enlace()

    async with uow:
        await uow.invite_links.add_unless_one_is_live(fuera)
        with pytest.raises(RuntimeError):
            async with uow:
                await uow.invite_links.add_unless_one_is_live(dentro)
                raise RuntimeError("falla")

    assert await _ids(uow) == {fuera.id}


async def test_outer_failure_undoes_everything():
    """U2"""
    uow = InMemoryInviteLinkUnitOfWork()
    fuera, dentro = _enlace(), _enlace()

    with pytest.raises(RuntimeError):
        async with uow:
            await uow.invite_links.add_unless_one_is_live(fuera)
            async with uow:
                await uow.invite_links.add_unless_one_is_live(dentro)
            raise RuntimeError("falla")

    assert await _ids(uow) == set()
