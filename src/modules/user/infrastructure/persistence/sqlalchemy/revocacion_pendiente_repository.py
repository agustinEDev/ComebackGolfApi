"""La cola de revocaciones de Apple con SQLAlchemy (async), en la sesión del UoW."""

import uuid

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.repositories.revocacion_pendiente_repository_interface import (
    RevocacionPendienteRepositoryInterface,
)
from src.modules.user.infrastructure.persistence.sqlalchemy.revocacion_pendiente_mapper import (
    apple_revocations_pending_table,
)


class SQLAlchemyRevocacionPendienteRepository(RevocacionPendienteRepositoryInterface):
    """La cola en `apple_revocations_pending`."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def save(self, revocacion: RevocacionPendiente) -> None:
        self._session.add(revocacion)
        await self._session.flush()

    async def find_by_id(self, id: uuid.UUID) -> RevocacionPendiente | None:
        return await self._session.get(RevocacionPendiente, id)

    async def find_pendientes(self, limite: int) -> list[RevocacionPendiente]:
        stmt = (
            select(RevocacionPendiente)
            .order_by(apple_revocations_pending_table.c.created_at)
            .limit(max(limite, 0))
            # Dos reintentos a la vez no toman la misma fila (ni revocan dos veces)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def delete(self, revocacion: RevocacionPendiente) -> None:
        stmt = delete(apple_revocations_pending_table).where(
            apple_revocations_pending_table.c.id == revocacion.id
        )
        await self._session.execute(stmt)
        await self._session.flush()
