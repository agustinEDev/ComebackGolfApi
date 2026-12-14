"""Unidad de trabajo de enlaces en memoria, para los tests."""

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
    """Sin transacciones de verdad: lo guardado se queda."""

    def __init__(self) -> None:
        self._invite_links = InMemoryInviteLinkRepository()

    @property
    def invite_links(self) -> InviteLinkRepositoryInterface:
        return self._invite_links

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return None

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    def is_active(self) -> bool:
        return True
