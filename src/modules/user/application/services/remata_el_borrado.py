"""
Lo que sigue a borrar (anonimizar) una cuenta por su dueño, ya confirmada la transacción
(ADR-059): el log y la auditoría, la limpieza de sus partidas rápidas, el correo de cuenta
eliminada, el aviso al buzón de la app y, lo último, revocar sus tokens de Apple.

Lo comparten el borrado desde la app y el que pide Apple cuando su dueño borra el Apple ID
con el que entraba (ADR-062): el mismo rastro, con `por` diciendo cuál. Nada de esto deshace
el borrado si falla.
"""

import logging
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum

from src.modules.user.application.ports.buzon_de_la_app_port import IBuzonDeLaApp
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.actividad_de_la_cuenta import (
    QuickMatchPurge,
    purga_sus_partidas_rapidas,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.value_objects.user_id import UserId

logger = logging.getLogger(__name__)


class PorQuien(StrEnum):
    """Quién borró la cuenta: su dueño desde la app, o Apple al borrar su Apple ID."""

    DUENO = "deleted"
    APPLE = "deleted_via_apple"


_AL_BUZON = {
    PorQuien.DUENO: (
        "[Cuenta] Account deleted by its owner",
        "Resultado: anonimizada por su dueño. No queda nada que hacer.\n",
    ),
    PorQuien.APPLE: (
        "[Cuenta] Account deleted after its Apple ID was deleted",
        "Resultado: anonimizada porque su dueño borró el Apple ID con el que entraba (aviso "
        "de Apple). No queda nada que hacer.\n",
    ),
}


@dataclass(frozen=True)
class CuentaBorrada:
    """Lo que hace falta para rematarla, leído antes de anonimizarla."""

    user_id: UserId
    destino: str
    nombre: str
    borradas: Mapping[str, int]
    # Los tokens de Apple encolados, para revocarlos ya confirmado el borrado (ADR-060)
    encoladas: tuple[RevocacionPendiente, ...] = ()


class RemataElBorrado:
    """Los pasos tras confirmar el borrado, en orden; ninguno deshace nada."""

    def __init__(
        self,
        *,
        email_service: IEmailService,
        buzon: IBuzonDeLaApp,
        security_audit: ISecurityAuditLogger,
        quick_match_purge: QuickMatchPurge | None = None,
        revocaciones: IntentaLasRevocaciones | None = None,
    ):
        self._email_service = email_service
        self._buzon = buzon
        self._security_audit = security_audit
        self._quick_match_purge = quick_match_purge
        self._revocaciones = revocaciones

    async def remata(
        self,
        borrada: CuentaBorrada,
        *,
        por: PorQuien,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> None:
        """Log y auditoría, partidas rápidas, correo, buzón y, lo último, Apple."""
        self._apunta(borrada, por, ip_address, user_agent)
        await purga_sus_partidas_rapidas(self._quick_match_purge, borrada.user_id)
        await self._avisa_al_usuario(borrada)
        await self._avisa_al_buzon(borrada.user_id, por)
        # Lo último: Apple, en su propia sesión y lo mejor posible (lo que falle, a la cola)
        if self._revocaciones is not None:
            await self._revocaciones.intenta(borrada.encoladas)

    def _apunta(
        self, borrada: CuentaBorrada, por: PorQuien, ip: str | None, agente: str | None
    ) -> None:
        """Al log de seguridad, ya hecho: si el log falla, el borrado vale igual."""
        logger.info(
            "Account %s anonymized (%s); rows removed: %s",
            borrada.user_id,
            por.value,
            dict(borrada.borradas),
        )
        registra_sin_romper(
            "Account deletion by owner",
            lambda: self._security_audit.log_account_deleted_by_owner(
                user_id=str(borrada.user_id),
                outcome=por.value,
                ip_address=ip or "unknown",
                user_agent=agente or "unknown",
                devices_revoked=borrada.borradas.get("user_devices", 0),
                tokens_revoked=borrada.borradas.get("refresh_tokens", 0),
            ),
        )

    async def _avisa_al_usuario(self, borrada: CuentaBorrada) -> None:
        """El correo de cuenta eliminada; si no sale, solo un aviso sin datos."""
        try:
            enviado = await self._email_service.send_account_deleted_notice(
                borrada.destino, borrada.nombre
            )
        except Exception as error:
            logger.warning("Account deletion email failed: %s", type(error).__name__)
            return
        if not enviado:
            logger.warning("Account deletion email could not be sent")

    async def _avisa_al_buzon(self, user_id: UserId, por: PorQuien) -> None:
        """
        El aviso al buzón de la app: el id y «anonimizada», sin «Responder a» (su correo
        ya no está). Si no sale, ERROR (Sentry) con el id, que no es un dato personal a la
        vista, y nunca su correo ni su nombre.
        """
        asunto, resultado = _AL_BUZON[por]
        texto = f"Cuenta: {user_id}\n{resultado}"
        try:
            enviado = await self._buzon.send(subject=asunto, text=texto, reply_to=None)
        except Exception as error:
            logger.error(
                "Account deletion notice for account %s failed: %s", user_id, type(error).__name__
            )
            return
        if not enviado:
            logger.error("Account deletion notice for account %s could not be sent", user_id)
