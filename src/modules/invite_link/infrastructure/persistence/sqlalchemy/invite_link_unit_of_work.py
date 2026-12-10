"""Unidad de trabajo SQLAlchemy de los enlaces de invitación (ADR-066)."""

from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.invite_link.domain.repositories.invite_link_repository_interface import (
    InviteLinkRepositoryInterface,
)
from src.modules.invite_link.domain.repositories.invite_link_unit_of_work_interface import (
    InviteLinkUnitOfWorkInterface,
)
from src.modules.invite_link.infrastructure.persistence.sqlalchemy.invite_link_repository import (
    SQLAlchemyInviteLinkRepository,
)


class SQLAlchemyInviteLinkUnitOfWork(InviteLinkUnitOfWorkInterface):
    """Confirma al salir sin error; si no, deshace."""

    def __init__(self, session: AsyncSession):
        self._session = session
        self._invite_links = SQLAlchemyInviteLinkRepository(session)

    @property
    def invite_links(self) -> InviteLinkRepositoryInterface:
        return self._invite_links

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
