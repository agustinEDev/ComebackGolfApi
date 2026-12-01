"""Player Report Repository - SQLAlchemy Implementation (1 dic 2026)."""

from datetime import datetime

from sqlalchemy import and_, exists, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from src.modules.social.domain.entities.player_report import (
    PlayerReport,
    ReportedAccountGoneError,
    ReporterAccountGoneError,
)
from src.modules.social.domain.repositories.player_report_repository_interface import (
    PlayerReportRepositoryInterface,
)
from src.modules.social.domain.value_objects.player_report_id import PlayerReportId
from src.modules.social.infrastructure.persistence.mappers.player_report_mapper import (
    FK_DE_QUIEN_DENUNCIA,
    FK_DEL_DENUNCIADO,
    player_reports_table,
)
from src.modules.user.domain.value_objects.user_id import UserId


class SQLAlchemyPlayerReportRepository(PlayerReportRepositoryInterface):
    """Implementacion asincrona del repositorio de denuncias."""

    def __init__(self, session: AsyncSession):
        self._session = session

    async def add(self, report: PlayerReport) -> None:
        self._session.add(report)

    async def add_now(self, report: PlayerReport) -> None:
        """
        Guarda y hace el flush: si una de las dos cuentas se borró entre la lectura y el
        guardado, la clave ajena choca aquí y sale el error del dominio de esa cuenta.
        Cualquier otro choque sube tal cual.
        """
        self._session.add(report)
        try:
            await self._session.flush()
        except IntegrityError as error:
            restriccion = _restriccion(error)
            if restriccion == FK_DEL_DENUNCIADO:
                raise ReportedAccountGoneError("The reported account is gone") from error
            if restriccion == FK_DE_QUIEN_DENUNCIA:
                raise ReporterAccountGoneError("The reporter's account is gone") from error
            raise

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

    async def exists_sent_or_pending_by_pair_since(
        self,
        reporter_id: UserId,
        reported_id: UserId,
        since: datetime,
        pending_since: datetime,
    ) -> bool:
        tabla = player_reports_table
        # Saliendo: reciente, sin fallar y sin callarse a propósito
        saliendo = and_(
            tabla.c.created_at > pending_since,
            tabla.c.notice_failed_at.is_(None),
            tabla.c.notice_skipped.is_(False),
        )
        stmt = select(
            exists().where(
                tabla.c.reporter_id == reporter_id,
                tabla.c.reported_id == reported_id,
                tabla.c.created_at > since,
                or_(tabla.c.notified.is_(True), saliendo),
            )
        )
        return bool((await self._session.execute(stmt)).scalar_one())

    async def mark_notified(self, report_id: PlayerReportId) -> None:
        await self._session.execute(
            update(player_reports_table)
            .where(player_reports_table.c.id == report_id)
            .values(notified=True)
        )

    async def mark_notice_failed(self, report_id: PlayerReportId, at: datetime) -> None:
        await self._session.execute(
            update(player_reports_table)
            .where(player_reports_table.c.id == report_id)
            .values(notice_failed_at=at)
        )


def _restriccion(error: IntegrityError) -> str | None:
    """El nombre de la restricción que saltó, si es una clave ajena (23503); si no, None."""
    origen = getattr(error.orig, "__cause__", None) or error.orig
    if getattr(origen, "sqlstate", None) != "23503":
        return None
    nombre = getattr(origen, "constraint_name", None)
    if nombre:
        return str(nombre)
    texto = str(error.orig)
    return next((n for n in (FK_DEL_DENUNCIADO, FK_DE_QUIEN_DENUNCIA) if n in texto), None)
