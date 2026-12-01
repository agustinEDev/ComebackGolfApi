"""
Caso de Uso: denunciar a un jugador (1 dic 2026).

La denuncia se guarda en `player_reports` y avisa al buzón de la app, en texto plano.
Al denunciado no se le dice nada ni le cambia nada: lo decide el dueño de la app.

Vive en el módulo social, y no en el de soporte, porque es una relación entre dos
jugadores, como la amistad y el bloqueo: necesita su unidad de trabajo (el tope diario
se cuenta con las denuncias bloqueadas) y la ficha de los dos. Lo único que comparte
con el soporte es el buzón, que le llega por su propio puerto.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from src.modules.social.application.bloqueos import me_bloqueo
from src.modules.social.application.dto.player_report_dto import (
    ReportPlayerRequestDTO,
    ReportPlayerResponseDTO,
)
from src.modules.social.application.exceptions import (
    ReportedPlayerNotFoundError,
    ReporterNotFoundError,
    ReportLimitReachedError,
)
from src.modules.social.application.ports.buzon_de_la_app_port import IBuzonDeLaApp
from src.modules.social.domain.entities.player_report import (
    MAX_REPORTS_PER_DAY,
    REPORTS_WINDOW,
    CannotReportYourselfError,
    PlayerReport,
    ReportedAccountGoneError,
    ReporterAccountGoneError,
)
from src.modules.social.domain.repositories.social_unit_of_work_interface import (
    SocialUnitOfWorkInterface,
)
from src.modules.social.domain.value_objects.report_reason import ReportReason
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona
from src.shared.domain.services.texto_plano import cuerpo_sin_control, en_una_linea

logger = logging.getLogger(__name__)

# El motivo en el aviso, en español (lo pidió Agustín, 1 dic 2026)
MOTIVO_EN_ESPANOL = {
    ReportReason.INAPPROPRIATE_PHOTO: "Foto inapropiada",
    ReportReason.OFFENSIVE_NAME: "Nombre o alias ofensivo",
    ReportReason.IMPERSONATION: "Se hace pasar por otra persona",
    ReportReason.HARASSMENT: "Acoso o insultos",
    ReportReason.OTHER: "Otro motivo",
}


class ReportPlayerUseCase:
    """Guarda la denuncia y, si no es repetida, avisa al buzón de la app."""

    def __init__(
        self,
        uow: SocialUnitOfWorkInterface,
        user_uow: UserUnitOfWorkInterface,
        buzon: IBuzonDeLaApp,
        *,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        """
        Args:
            uow: Unit of Work social (las denuncias)
            user_uow: Unit of Work de usuarios (la ficha de los dos)
            buzon: El buzón de la app
            reloj: La hora de ahora, sin zona (los tests la fijan)
        """
        self._uow = uow
        self._user_uow = user_uow
        self._buzon = buzon
        self._reloj = reloj

    async def execute(self, request: ReportPlayerRequestDTO) -> ReportPlayerResponseDTO:
        """
        Raises:
            CannotReportYourselfError: si se denuncia a sí mismo
            ReporterNotFoundError: si la cuenta de quien denuncia ya no está
            ReportedPlayerNotFoundError: si el denunciado no existe, está desactivado o
                ha bloqueado a quien denuncia (las tres, igual: no delata nada)
            ReportLimitReachedError: si ya ha hecho 10 en 24 horas (no se guarda)
        """
        reporter_id = UserId(request.reporter_id)
        reported_id = UserId(request.reported_id)
        if reporter_id == reported_id:
            raise CannotReportYourselfError("You cannot report yourself.")

        async with self._user_uow:
            reporter = await self._user_uow.users.find_by_id(reporter_id)
            reported = await self._user_uow.users.find_by_id(reported_id)
        if reporter is None:
            raise ReporterNotFoundError("The reporter's account is gone")
        if reported is None or not reported.is_active:
            raise ReportedPlayerNotFoundError(f"User not found: {request.reported_id}")

        ahora = self._reloj()
        desde = ahora - REPORTS_WINDOW
        async with self._uow:
            # Quien le bloqueó no existe para él (F-09): como el front, que no lo ofrece
            bloqueado = await me_bloqueo(self._uow.friendships, reporter_id, reported_id)
        if bloqueado:
            raise ReportedPlayerNotFoundError(f"User not found: {request.reported_id}")

        async with self._uow:
            # Con las suyas bloqueadas: dos a la vez cuentan una detrás de otra
            await self._uow.player_reports.lock_reporter(reporter_id)
            if (
                await self._uow.player_reports.count_by_reporter_since(reporter_id, desde)
                >= MAX_REPORTS_PER_DAY
            ):
                limite_alcanzado = True
            else:
                limite_alcanzado = False
                # Solo calla una ya avisada: una sin avisar (saliendo o fallida) no,
                # así ninguna se pierde (alguna vez llegarán dos avisos)
                repetida = await self._uow.player_reports.exists_sent_by_pair_since(
                    reporter_id, reported_id, desde
                )
                report = PlayerReport.create(
                    reporter_id=reporter_id,
                    reported_id=reported_id,
                    reason=request.reason,
                    # Sin caracteres de control antes de guardar: Postgres no admite un
                    # NUL en un texto, y el INSERT daría un 500
                    details=(
                        cuerpo_sin_control(request.details) if request.details is not None else None
                    ),
                    created_at=ahora,
                    # Se calla porque otra del mismo al mismo ya avisó: queda constancia
                    notice_skipped=repetida,
                )
                try:
                    await self._uow.player_reports.add_now(report)
                except ReportedAccountGoneError as error:
                    # Se borró entre la lectura y el guardado: como si no existiera
                    raise ReportedPlayerNotFoundError(
                        f"User not found: {request.reported_id}"
                    ) from error
                except ReporterAccountGoneError as error:
                    raise ReporterNotFoundError("The reporter's account is gone") from error
        if limite_alcanzado:
            # Sin quién: el id de una cuenta tampoco hace falta para saber que pasa
            logger.warning("Player report daily limit reached")
            raise ReportLimitReachedError("Report limit reached")

        if not repetida:
            enviado = await self._avisa(report, str(reporter.email.value), reported.display_name)
            await self._apunta_el_aviso(report, enviado)

        return ReportPlayerResponseDTO(
            message="Thank you. We have received your report and will review it."
        )

    async def _apunta_el_aviso(self, report: PlayerReport, enviado: bool) -> None:
        """
        Apunta si el aviso salió o falló. La denuncia ya está guardada: si apuntarlo
        falla, se dice en el log (sin datos personales) y la respuesta sigue siendo 201.
        """
        try:
            async with self._uow:
                if enviado:
                    await self._uow.player_reports.mark_notified(report.id)
                else:
                    # Fallido, apuntado: la siguiente del mismo al mismo avisará
                    await self._uow.player_reports.mark_notice_failed(report.id, self._reloj())
        except Exception as error:
            # El id de la denuncia y si salió: para apuntarlo a mano (sin datos personales)
            logger.warning(
                "Could not record the notice outcome of player report %s (sent=%s): %s",
                report.id,
                enviado,
                type(error).__name__,
            )

    async def _avisa(self, report: PlayerReport, correo: str, nombre_publico: str) -> bool:
        """El aviso al buzón, en texto plano; si no sale, la denuncia queda sin avisar."""
        texto = (
            "Denuncia de un jugador\n\n"
            f"Denuncia: {report.reporter_id}\n"
            f"Su correo: {correo} (correo de su cuenta, puede estar sin verificar)\n"
            f"Denunciado: {report.reported_id}\n"
            f"Nombre público: {en_una_linea(nombre_publico, '(sin nombre)')}\n"
            f"Motivo: {MOTIVO_EN_ESPANOL[report.reason]} ({report.reason.value})\n\n"
            "Detalles (texto escrito por quien denuncia, sin comprobar):\n"
            f"{cuerpo_sin_control(report.details or '(sin detalles)')}\n"
        )
        try:
            enviado = await self._buzon.send(
                subject=f"[Denuncia · {MOTIVO_EN_ESPANOL[report.reason]}] {report.reported_id}",
                text=texto,
                reply_to=correo,
            )
        except Exception as error:
            logger.warning("Player report notice failed: %s", type(error).__name__)
            return False
        if not enviado:
            logger.warning("Player report notice could not be sent")
        return bool(enviado)
