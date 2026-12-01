"""Entidad: PlayerReport — la denuncia de un jugador por otro (1 dic 2026)."""

from datetime import datetime, timedelta

from src.modules.social.domain.value_objects.player_report_id import PlayerReportId
from src.modules.social.domain.value_objects.report_reason import ReportReason
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

# Cuántas denuncias puede hacer un jugador en 24 horas, a quien sea
MAX_REPORTS_PER_DAY = 10
REPORTS_WINDOW = timedelta(hours=24)
# Una denuncia sin avisar ni fallida de hace menos de esto puede estar mandando su aviso
# ahora mismo: otra del mismo al mismo no manda un segundo (dos a la vez, 1 dic 2026)
NOTICE_IN_PROGRESS_WINDOW = timedelta(minutes=5)
# Los detalles, en texto libre y opcionales
MAX_DETAILS_LENGTH = 500


class CannotReportYourselfError(ValueError):
    """Nadie se denuncia a sí mismo."""

    error_code = "CANNOT_REPORT_YOURSELF"


class ReportedAccountGoneError(Exception):
    """La cuenta denunciada se borró antes de guardar la denuncia (su clave ajena choca)."""


class ReporterAccountGoneError(Exception):
    """La cuenta de quien denuncia se borró antes de guardar la denuncia."""


class PlayerReport:
    """
    Un jugador denuncia a otro: una foto, un nombre, una suplantación, acoso u otra cosa.

    Al denunciado no se le dice nada ni le cambia nada: la denuncia la lee el dueño de la
    app en su buzón y decide. `notified` dice si ese aviso salió: una segunda denuncia
    de la misma persona al mismo jugador en 24 horas se guarda sin volver a avisar.
    """

    def __init__(
        self,
        id: PlayerReportId,
        reporter_id: UserId,
        reported_id: UserId,
        reason: ReportReason,
        details: str | None = None,
        created_at: datetime | None = None,
        notified: bool = False,
        notice_failed_at: datetime | None = None,
        notice_skipped: bool = False,
    ):
        if reporter_id == reported_id:
            raise CannotReportYourselfError("You cannot report yourself.")
        if details is not None and len(details) > MAX_DETAILS_LENGTH:
            raise ValueError(f"details cannot exceed {MAX_DETAILS_LENGTH} characters")
        self._id = id
        self._reporter_id = reporter_id
        self._reported_id = reported_id
        self._reason = ReportReason(reason)
        self._details = self._limpia(details)
        self._created_at = created_at or ahora_utc_sin_zona()
        self._notified = notified
        self._notice_failed_at = notice_failed_at
        self._notice_skipped = notice_skipped

    @classmethod
    def create(
        cls,
        reporter_id: UserId,
        reported_id: UserId,
        reason: ReportReason,
        details: str | None = None,
        created_at: datetime | None = None,
        notice_skipped: bool = False,
    ) -> "PlayerReport":
        """
        Una denuncia nueva, sin avisar todavía; con `notice_skipped`, una que no avisa
        porque otra del mismo al mismo ya avisó o está avisando.
        """
        return cls(
            id=PlayerReportId.generate(),
            reporter_id=reporter_id,
            reported_id=reported_id,
            reason=reason,
            details=details,
            created_at=created_at,
            notice_skipped=notice_skipped,
        )

    @property
    def id(self) -> PlayerReportId:
        return self._id

    @property
    def reporter_id(self) -> UserId:
        return self._reporter_id

    @property
    def reported_id(self) -> UserId:
        return self._reported_id

    @property
    def reason(self) -> ReportReason:
        return self._reason

    @property
    def details(self) -> str | None:
        return self._details

    @property
    def created_at(self) -> datetime:
        return self._created_at

    @property
    def notified(self) -> bool:
        return self._notified

    @property
    def notice_skipped(self) -> bool:
        """
        Si no avisó a propósito, por otra del mismo al mismo: nunca está «saliendo», así
        que no calla a la siguiente.
        """
        return self._notice_skipped

    @property
    def notice_failed_at(self) -> datetime | None:
        """Cuándo falló su aviso al buzón; None si salió o aún no se sabe."""
        return self._notice_failed_at

    def mark_notified(self) -> None:
        """El aviso al buzón de la app salió."""
        self._notified = True

    def mark_notice_failed(self, at: datetime) -> None:
        """
        Su aviso no salió: la siguiente denuncia del mismo al mismo tiene que avisar,
        aunque llegue dentro de los minutos en que un aviso podría estar saliendo.
        """
        self._notice_failed_at = at

    @staticmethod
    def _limpia(details: str | None) -> str | None:
        """Unos detalles en blanco son lo mismo que no tenerlos."""
        if details is None:
            return None
        return details.strip() or None
