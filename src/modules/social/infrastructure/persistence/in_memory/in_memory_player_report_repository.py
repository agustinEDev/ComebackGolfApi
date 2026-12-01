"""In-Memory Player Report Repository para testing (1 dic 2026)."""

from datetime import datetime

from src.modules.social.domain.entities.player_report import PlayerReport
from src.modules.social.domain.repositories.player_report_repository_interface import (
    PlayerReportRepositoryInterface,
)
from src.modules.social.domain.value_objects.player_report_id import PlayerReportId
from src.modules.user.domain.value_objects.user_id import UserId


class InMemoryPlayerReportRepository(PlayerReportRepositoryInterface):
    """Las denuncias en un diccionario."""

    def __init__(self):
        self._reports: dict[PlayerReportId, PlayerReport] = {}

    async def add(self, report: PlayerReport) -> None:
        self._reports[report.id] = report

    async def add_now(self, report: PlayerReport) -> None:
        # En memoria no hay claves ajenas que puedan chocar
        await self.add(report)

    async def find_by_id(self, report_id: PlayerReportId) -> PlayerReport | None:
        return self._reports.get(report_id)

    async def lock_reporter(self, reporter_id: UserId) -> None:
        # En memoria no hay transacciones concurrentes que serializar
        return None

    async def count_by_reporter_since(self, reporter_id: UserId, since: datetime) -> int:
        return sum(
            1
            for r in self._reports.values()
            if r.reporter_id == reporter_id and r.created_at > since
        )

    async def exists_sent_or_pending_by_pair_since(
        self,
        reporter_id: UserId,
        reported_id: UserId,
        since: datetime,
        pending_since: datetime,
    ) -> bool:
        return any(
            r.reporter_id == reporter_id
            and r.reported_id == reported_id
            and r.created_at > since
            and (
                r.notified
                or (
                    r.created_at > pending_since
                    and r.notice_failed_at is None
                    and not r.notice_skipped
                )
            )
            for r in self._reports.values()
        )

    async def mark_notified(self, report_id: PlayerReportId) -> None:
        if report_id in self._reports:
            self._reports[report_id].mark_notified()

    async def mark_notice_failed(self, report_id: PlayerReportId, at: datetime) -> None:
        if report_id in self._reports:
            self._reports[report_id].mark_notice_failed(at)

    def all(self) -> list[PlayerReport]:
        """Todas, para los tests."""
        return list(self._reports.values())
