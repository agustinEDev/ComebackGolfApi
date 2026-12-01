"""Interfaz del repositorio de denuncias de jugadores (1 dic 2026)."""

from abc import ABC, abstractmethod
from datetime import datetime

from src.modules.social.domain.entities.player_report import PlayerReport
from src.modules.social.domain.value_objects.player_report_id import PlayerReportId
from src.modules.user.domain.value_objects.user_id import UserId


class PlayerReportRepositoryInterface(ABC):
    """Acceso a las denuncias."""

    @abstractmethod
    async def add(self, report: PlayerReport) -> None:
        """Guarda una denuncia nueva."""

    @abstractmethod
    async def add_now(self, report: PlayerReport) -> None:
        """
        Guarda la denuncia y la envía ya, dentro de la transacción abierta: si una de las
        dos cuentas acaba de borrarse, lo dice aquí.

        Raises:
            ReportedAccountGoneError: si la cuenta denunciada ya no existe
            ReporterAccountGoneError: si la de quien denuncia ya no existe
        """

    @abstractmethod
    async def find_by_id(self, report_id: PlayerReportId) -> PlayerReport | None:
        """La denuncia, o None."""

    @abstractmethod
    async def lock_reporter(self, reporter_id: UserId) -> None:
        """
        Bloquea las denuncias de ese jugador hasta el final de la transacción: dos a la
        vez cuentan y guardan una detrás de otra, y el tope diario no se pasa.
        """

    @abstractmethod
    async def count_by_reporter_since(self, reporter_id: UserId, since: datetime) -> int:
        """Cuántas ha hecho ese jugador desde `since`."""

    @abstractmethod
    async def exists_sent_or_pending_by_pair_since(
        self,
        reporter_id: UserId,
        reported_id: UserId,
        since: datetime,
        pending_since: datetime,
    ) -> bool:
        """
        Si ese jugador ya denunció a ese otro desde `since` con un aviso que salió, o
        desde `pending_since` con uno que aún puede estar saliendo (ni avisada, ni
        fallida, ni callada a propósito): dos a la vez no mandan dos. Una fallida o una
        callada nunca cuentan.
        """

    @abstractmethod
    async def mark_notified(self, report_id: PlayerReportId) -> None:
        """Apunta que el aviso de esa denuncia salió."""

    @abstractmethod
    async def mark_notice_failed(self, report_id: PlayerReportId, at: datetime) -> None:
        """Apunta que el aviso de esa denuncia falló."""
