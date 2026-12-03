"""La cola de revocaciones de Apple, en memoria (el gemelo del de SQLAlchemy, para tests)."""

import uuid
from datetime import datetime

from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.repositories.revocacion_pendiente_repository_interface import (
    RevocacionPendienteRepositoryInterface,
)


class InMemoryRevocacionPendienteRepository(RevocacionPendienteRepositoryInterface):
    """La cola en un diccionario, por id."""

    def __init__(self) -> None:
        self._filas: dict[uuid.UUID, RevocacionPendiente] = {}

    async def save(self, revocacion: RevocacionPendiente) -> None:
        self._filas[revocacion.id] = revocacion

    async def find_by_id(self, id: uuid.UUID) -> RevocacionPendiente | None:
        return self._filas.get(id)

    async def find_vencidas(self, ahora: datetime, limite: int) -> list[RevocacionPendiente]:
        vencidas = [r for r in self._filas.values() if r.toca(ahora)]
        return sorted(vencidas, key=lambda r: r.created_at)[: max(limite, 0)]

    async def find_pendientes(self, limite: int) -> list[RevocacionPendiente]:
        return sorted(self._filas.values(), key=lambda r: r.created_at)[: max(limite, 0)]

    async def delete(self, revocacion: RevocacionPendiente) -> None:
        self._filas.pop(revocacion.id, None)
