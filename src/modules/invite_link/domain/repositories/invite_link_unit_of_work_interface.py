"""La unidad de trabajo del módulo de enlaces de invitación."""

from abc import abstractmethod

from src.modules.invite_link.domain.repositories.invite_link_repository_interface import (
    InviteLinkRepositoryInterface,
)
from src.shared.domain.repositories.unit_of_work_interface import UnitOfWorkInterface


class InviteLinkUnitOfWorkInterface(UnitOfWorkInterface):
    """Con el repositorio de enlaces."""

    @property
    @abstractmethod
    def invite_links(self) -> InviteLinkRepositoryInterface:
        pass
