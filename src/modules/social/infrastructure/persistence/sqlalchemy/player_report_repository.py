"""Player Report Repository - SQLAlchemy Implementation (1 dic 2026)."""

from datetime import datetime

from sqlalchemy import exists, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.social.domain.entities.player_report import PlayerReport
from src.modules.social.domain.repositories.player_report_repository_interface import (
    PlayerReportRepositoryInterface,
)
from src.modules.social.domain.value_objects.player_report_id import PlayerReportId
from src.modules.social.infrastructure.persistence.mappers.player_report_mapper import (
    player_reports_table,
)
from src.modules.user.domain.value_objects.user_id import UserId


class SQLAlchemyPlayerReportRepository(PlayerReportRepositoryInterface):
    """Implementacion asincrona del repositorio de denuncias."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, report: PlayerReport) -> None:
        self._session.add(report)

    async def find_by_id(self, report_id: PlayerReportId) -> PlayerReport | None:
        return await self._session.get(PlayerReport, report_id)

    async def lock_reporter(self, reporter_id: UserId) -> None:
        """
        `pg_advisory_xact_lock` con una clave por jugador, como la galería (F-17): lo
        suelta Postgres al acabar la transacción. Sin bloquear la fila de `users`, que es
        de otro módulo y frenaría su login mientras tanto.
        """
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:clave, 0))"),
            {"clave": f"player-reports:{reporter_id.value}"},
        )

    async def count_by_reporter_since(self, reporter_id: UserId, since: datetime) -> int:
        stmt = (
            select(func.count())
            .select_from(player_reports_table)
            .where(
                player_reports_table.c.reporter_id == reporter_id,
                player_reports_table.c.created_at > since,
            )
        )
        return int((await self._session.execute(stmt)).scalar_one())

    async def exists_notified_by_pair_since(
        self, reporter_id: UserId, reported_id: UserId, since: datetime
    ) -> bool:
        stmt = select(
            exists().where(
                player_reports_table.c.reporter_id == reporter_id,
                player_reports_table.c.reported_id == reported_id,
                player_reports_table.c.created_at > since,
                player_reports_table.c.notified.is_(True),
            )
        )
        return bool((await self._session.execute(stmt)).scalar_one())

    async def mark_notified(self, report_id: PlayerReportId) -> None:
        await self._session.execute(
            update(player_reports_table)
            .where(player_reports_table.c.id == report_id)
            .values(notified=True)
        )
