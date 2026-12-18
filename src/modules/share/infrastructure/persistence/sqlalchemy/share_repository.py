"""Repositorio SQLAlchemy de los compartidos (ADR-069)."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.share.domain.entities.share import Share
from src.modules.share.domain.repositories.share_repository_interface import (
    ShareRepositoryInterface,
)
from src.modules.share.infrastructure.persistence.instantanea_en_json import en_json
from src.modules.share.infrastructure.persistence.sqlalchemy.share_mapper import shares_table
from src.modules.user.domain.value_objects.user_id import UserId


class SQLAlchemyShareRepository(ShareRepositoryInterface):
    """Sobre la sesión de la petición."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, share: Share) -> None:
        """
        Raises:
            InstantaneaInvalidaError: Si la instantánea no cabe (se mira antes de guardar)
        """
        if share.instantanea is not None:
            en_json(share.instantanea)
        self._session.add(share)

    async def update(self, share: Share) -> None:
        # Ya está en la sesión (se leyó con ella): el flush lleva los cambios
        await self._session.merge(share)

    async def find_by_huella(self, huella: str) -> Share | None:
        resultado = await self._session.execute(
            select(Share).where(shares_table.c.fingerprint == huella)
        )
        return resultado.scalar_one_or_none()

    async def bloquea_la_cuota(self, user_id: UserId) -> None:
        """Un bloqueo consultivo de la transacción, con la clave de la cuota de la cuenta."""
        await self._session.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"share-quota:{user_id}", 0)))
        )

    async def count_created_by_since(self, user_id: UserId, desde: datetime) -> int:
        """Por el índice de (`shared_by`, `created_at`)."""
        c = shares_table.c
        resultado = await self._session.execute(
            select(func.count())
            .select_from(shares_table)
            .where(c.shared_by == user_id, c.created_at >= desde)
        )
        return resultado.scalar_one()
