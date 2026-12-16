"""La unidad de trabajo del módulo de compartir."""

from abc import abstractmethod

from src.modules.share.domain.repositories.share_repository_interface import (
    ShareRepositoryInterface,
)
from src.shared.domain.repositories.unit_of_work_interface import UnitOfWorkInterface


class ShareUnitOfWorkInterface(UnitOfWorkInterface):
    """Con el repositorio de compartidos."""

    @property
    @abstractmethod
    def shares(self) -> ShareRepositoryInterface:
        pass
