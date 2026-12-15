"""Unidad de trabajo de enlaces en memoria, para los tests."""

import copy

from src.modules.invite_link.domain.repositories.invite_link_repository_interface import (
    InviteLinkRepositoryInterface,
)
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.invite_link.infrastructure.persistence.in_memory.in_memory_invite_link_repository import (
    InMemoryInviteLinkRepository,
)


class InMemoryInviteLinkUnitOfWork(InviteLinkUnitOfWorkInterface):
    """
    Una transacción de mentira: lo de dentro de un `async with` que falla se deshace, como
    en la base (el enlace gastado con una entrada que no llega a hacerse, ADR-067).
    """

    def __init__(self) -> None:
        self._invite_links = InMemoryInviteLinkRepository()

    @property
    def invite_links(self) -> InviteLinkRepositoryInterface:
        return self._invite_links

    async def __aenter__(self):
        self._antes = copy.deepcopy(self._invite_links._links)
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if exc_type is not None:
            self._invite_links._links = self._antes

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    def is_active(self) -> bool:
        return True
