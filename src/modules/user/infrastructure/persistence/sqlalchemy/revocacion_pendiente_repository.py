"""La cola de revocaciones de Apple con SQLAlchemy (async), en la sesión del UoW."""

import uuid
from datetime import datetime

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.user.domain.entities.revocacion_pendiente import (
    MAXIMO_DE_INTENTOS,
    RevocacionPendiente,
    espera_tras,
)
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

    async def find_vencidas(self, ahora: datetime, limite: int) -> list[RevocacionPendiente]:
        tabla = apple_revocations_pending_table
        stmt = (
            select(RevocacionPendiente)
            .where(tabla.c.attempts < MAXIMO_DE_INTENTOS)
            .where(or_(tabla.c.next_attempt_at.is_(None), tabla.c.next_attempt_at <= ahora))
            .order_by(tabla.c.created_at)
            .limit(max(limite, 0))
            # Dos reintentos a la vez no toman la misma fila (ni revocan dos veces)
            .with_for_update(skip_locked=True)
        )
        result = await self._session.execute(stmt)
        return list(result.scalars().all())

    async def reclama(
        self, ahora: datetime, limite: int, hasta: datetime
    ) -> list[RevocacionPendiente]:
        reclamadas = await self.find_vencidas(ahora, limite)
        for revocacion in reclamadas:
            revocacion.reclamada_hasta(hasta)
        await self._session.flush()
        return reclamadas

    async def registra_un_fallo(self, id: uuid.UUID, cuando: datetime) -> int | None:
        tabla = apple_revocations_pending_table
        # Sumado en la base de datos: dos fallos a la vez cuentan los dos
        intentos = (
            await self._session.execute(
                update(tabla)
                .where(tabla.c.id == id)
                .values(attempts=tabla.c.attempts + 1, last_error_at=cuando)
                .returning(tabla.c.attempts)
            )
        ).scalar_one_or_none()
        if intentos is None:
            return None
        await self._session.execute(
            update(tabla)
            .where(tabla.c.id == id)
            .values(next_attempt_at=cuando + espera_tras(intentos))
        )
        return int(intentos)

    async def cuenta_agotadas(self) -> int:
        tabla = apple_revocations_pending_table
        stmt = select(func.count()).select_from(tabla).where(tabla.c.attempts >= MAXIMO_DE_INTENTOS)
        return int((await self._session.execute(stmt)).scalar_one())

    async def purga_agotadas(self, antes_de: datetime) -> int:
        tabla = apple_revocations_pending_table
        resultado = await self._session.execute(
            delete(tabla)
            .where(tabla.c.attempts >= MAXIMO_DE_INTENTOS)
            .where(tabla.c.last_error_at < antes_de)
            .returning(tabla.c.id)
        )
        return len(resultado.all())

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
