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

    async def find_vencidas(self, ahora: datetime, limite: int) -> list[RevocacionPendiente]:
        vencidas = [r for r in self._filas.values() if r.toca(ahora)]
        return sorted(vencidas, key=lambda r: r.created_at)[: max(limite, 0)]

    async def reclama(
        self, ahora: datetime, limite: int, hasta: datetime
    ) -> list[RevocacionPendiente]:
        reclamadas = await self.find_vencidas(ahora, limite)
        for revocacion in reclamadas:
            revocacion.reclamada_hasta(hasta)
        return reclamadas

    async def registra_un_fallo(self, id: uuid.UUID, cuando: datetime) -> int | None:
        revocacion = self._filas.get(id)
        if revocacion is None:
            return None
        revocacion.anota_un_fallo(cuando)
        return revocacion.attempts

    async def agota(self, id: uuid.UUID, cuando: datetime) -> bool:
        revocacion = self._filas.get(id)
        if revocacion is None:
            return False
        revocacion.agota(cuando)
        return True

    async def cuenta_agotadas(self) -> int:
        return sum(1 for r in self._filas.values() if r.agotada)

    async def purga_agotadas(self, antes_de: datetime) -> int:
        viejas = [
            r.id
            for r in self._filas.values()
            if r.agotada and r.last_error_at is not None and r.last_error_at < antes_de
        ]
        for id_ in viejas:
            del self._filas[id_]
        return len(viejas)

    def todas(self) -> list[RevocacionPendiente]:
        """Toda la cola, la más antigua primero. Solo para los tests: no es del puerto."""
        return sorted(self._filas.values(), key=lambda r: r.created_at)

    async def delete(self, revocacion: RevocacionPendiente) -> None:
        self._filas.pop(revocacion.id, None)
