"""Unidad de trabajo SQLAlchemy de los compartidos (ADR-069)."""

from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.share.domain.repositories.share_repository_interface import (
    ShareRepositoryInterface,
)
from src.modules.share.domain.repositories.share_unit_of_work_interface import (
    ShareUnitOfWorkInterface,
)
from src.modules.share.infrastructure.persistence.sqlalchemy.share_repository import (
    SQLAlchemyShareRepository,
)


class SQLAlchemyShareUnitOfWork(ShareUnitOfWorkInterface):
    """Confirma al salir sin error; si no, deshace."""

    def __init__(self, session: AsyncSession):
        self._session = session
        self._shares = SQLAlchemyShareRepository(session)

    @property
    def shares(self) -> ShareRepositoryInterface:
        return self._shares

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if exc_type:
            await self.rollback()
        else:
            try:
                await self.commit()
            except Exception:
                await self.rollback()
                raise

    async def commit(self) -> None:
        await self._session.commit()

    async def rollback(self) -> None:
        await self._session.rollback()

    async def flush(self) -> None:
        await self._session.flush()

    def is_active(self) -> bool:
        return self._session.is_active
