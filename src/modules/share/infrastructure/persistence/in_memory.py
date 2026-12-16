"""Los compartidos en memoria, para los tests (ADR-068)."""

import copy
from datetime import datetime

from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.repositories.share_repository_interface import (
    ShareRepositoryInterface,
)
from src.modules.share.domain.repositories.share_unit_of_work_interface import (
    ShareUnitOfWorkInterface,
)
from src.modules.share.infrastructure.persistence.instantanea_en_json import en_json
from src.modules.user.domain.value_objects.user_id import UserId


class InMemoryShareRepository(ShareRepositoryInterface):
    """Por huella."""

    def __init__(self) -> None:
        self._por_huella: dict[str, Share] = {}
        # Las cuotas bloqueadas, en orden (en memoria no hay concurrencia que serializar)
        self.cuotas_bloqueadas: list[UserId] = []

    async def add(self, share: Share) -> None:
        if share.instantanea is not None:
            en_json(share.instantanea)
        self._por_huella[share.huella] = share

    async def update(self, share: Share) -> None:
        self._por_huella[share.huella] = share

    async def find_by_huella(self, huella: str) -> Share | None:
        return self._por_huella.get(huella)

    async def bloquea_la_cuota(self, user_id: UserId) -> None:
        self.cuotas_bloqueadas.append(user_id)

    async def count_created_by_since(self, user_id: UserId, desde: datetime) -> int:
        return sum(
            1 for s in self._por_huella.values() if s.shared_by == user_id and s.created_at >= desde
        )


class InMemoryShareUnitOfWork(ShareUnitOfWorkInterface):
    """
    Lo de dentro de un `async with` que falla se deshace, como en la base: las altas y
    también los cambios de los compartidos que ya estaban (el mismo objeto vuelve a su
    estado); los anidados, con una pila.
    """

    def __init__(self) -> None:
        self._shares = InMemoryShareRepository()
        self._antes: list[dict[str, tuple[Share, dict]]] = []

    @property
    def shares(self) -> InMemoryShareRepository:
        return self._shares

    async def __aenter__(self):
        self._antes.append(
            {h: (s, copy.deepcopy(vars(s))) for h, s in self._shares._por_huella.items()}
        )
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        antes = self._antes.pop()
        if exc_type is not None:
            for share, estado in antes.values():
                vars(share).clear()
                vars(share).update(estado)
            self._shares._por_huella = {h: s for h, (s, _) in antes.items()}

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def flush(self) -> None:
        return None

    def is_active(self) -> bool:
        return True


__all__ = ["InMemoryShareRepository", "InMemoryShareUnitOfWork"]
