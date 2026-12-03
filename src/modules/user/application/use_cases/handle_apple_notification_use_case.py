"""
Caso de Uso: atender un aviso de servidor a servidor de Apple (ADR-062, 3 dic 2026).

Decidido por Agustín:

- `consent-revoked` (retiró el permiso a la app) y `account-delete` (borró su Apple ID):
  se quita ESE vínculo de Apple y se cierran las sesiones de la cuenta. La cuenta NUNCA se
  borra: si Apple era su única forma de entrar, se queda sin ninguna hasta que la recupere
  con «¿Olvidaste tu contraseña?», que le pone una. Sus tokens de Apple se encolan para
  revocarlos, como al desvincular (ya no valen, y Apple responde 200: inofensivo).
- `email-disabled` / `email-enabled`: se apunta en el vínculo si Apple reenvía su correo
  de reenvío. Sin correos nuevos.
- Idempotente: el mismo aviso dos veces deja lo mismo. Un aviso anterior al vínculo (un
  reenvío viejo, o el de un vínculo que ya se quitó y se volvió a hacer) no le toca.
- Un `sub` sin vínculo o un tipo desconocido: se acepta y no se hace nada.

Nunca va al log el `sub` ni el correo.
"""

import logging
from enum import StrEnum

from src.modules.user.application.dto.apple_dto import (
    HandleAppleNotificationRequestDTO,
    HandleAppleNotificationResponseDTO,
)
from src.modules.user.application.ports.notificaciones_de_apple_port import (
    AvisoDeApple,
    ILectorDeAvisosDeApple,
    TipoDeAvisoDeApple,
)
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.encola_la_revocacion import encola_la_revocacion
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.application.services.revoca_sus_sesiones import revoca_sus_sesiones
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

_QUITAN_EL_VINCULO = frozenset(
    {TipoDeAvisoDeApple.PERMISO_RETIRADO, TipoDeAvisoDeApple.CUENTA_BORRADA}
)


class Resultado(StrEnum):
    """Qué se hizo con un aviso válido."""

    DESVINCULADO = "unlinked"
    APUNTADO = "recorded"
    IGNORADO = "ignored"


def _llega_tarde(aviso: AvisoDeApple, vinculo: UserOAuthAccount) -> bool:
    """Si el evento pasó antes de hacerse el vínculo: no es de este vínculo."""
    return aviso.ocurrio is not None and aviso.ocurrio < vinculo.created_at


class HandleAppleNotificationUseCase:
    """Atiende un aviso de Apple ya recibido."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        lector: ILectorDeAvisosDeApple,
        revocaciones: IntentaLasRevocaciones,
        *,
        security_audit: ISecurityAuditLogger,
    ):
        """
        Args:
            uow: Unit of Work de usuarios
            lector: Comprueba el JWT del aviso
            revocaciones: Revoca ya, tras confirmar, los tokens encolados
            security_audit: El log de seguridad
        """
        self._uow = uow
        self._lector = lector
        self._revocaciones = revocaciones
        self._security_audit = security_audit

    async def execute(
        self, request: HandleAppleNotificationRequestDTO
    ) -> HandleAppleNotificationResponseDTO:
        """
        Casos (ADR-062):

        | Aviso                                 | Vínculo del `sub`        | Resultado    |
        |---------------------------------------|--------------------------|--------------|
        | firma o claims que no valen           | -                        | excepción    |
        | tipo desconocido                      | cualquiera               | ignored      |
        | cualquiera conocido                   | no hay                   | ignored      |
        | cualquiera conocido                   | hecho después del evento | ignored      |
        | consent-revoked / account-delete      | hay                      | unlinked: sin|
        |                                       |                          | vínculo, sin |
        |                                       |                          | sesiones,    |
        |                                       |                          | tokens a la  |
        |                                       |                          | cola; cuenta |
        |                                       |                          | intacta      |
        | email-disabled                        | hay                      | recorded     |
        | email-enabled                         | hay                      | recorded     |

        Raises:
            AvisoDeAppleInvalidoError: Si el aviso no es de Apple o no vale
        """
        aviso = await self._lector.lee(request.payload)
        if aviso.tipo is None:
            resultado = Resultado.IGNORADO
        elif aviso.tipo in _QUITAN_EL_VINCULO:
            resultado = await self._desvincula(aviso, request)
        else:
            resultado = await self._apunta_el_reenvio(aviso)
        # El tipo y qué se hizo; nunca el `sub` ni el correo
        logger.info(
            "Apple notification %s: %s",
            aviso.tipo.value if aviso.tipo else "unknown",
            resultado.value,
        )
        return HandleAppleNotificationResponseDTO(result=resultado.value)

    async def _vinculo_bloqueado(self, aviso: AvisoDeApple) -> UserOAuthAccount | None:
        """
        Dentro de la transacción abierta: el vínculo de Apple de ese `sub`, con la cuenta
        bloqueada y luego el vínculo (el orden del ADR-059), leído otra vez tras bloquear;
        None si no hay, o si es posterior al evento.
        """
        vinculo = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
            OAuthProvider.APPLE, aviso.subject
        )
        if vinculo is None or _llega_tarde(aviso, vinculo):
            return None
        if await self._uow.users.find_by_id_for_update(vinculo.user_id) is None:
            return None
        bloqueado = await self._uow.oauth_accounts.find_by_id_for_update(vinculo.id)
        # Otro aviso igual, a la vez, pudo quitarlo mientras se esperaba al bloqueo
        if bloqueado is None or _llega_tarde(aviso, bloqueado):
            return None
        return bloqueado

    async def _desvincula(
        self, aviso: AvisoDeApple, request: HandleAppleNotificationRequestDTO
    ) -> Resultado:
        """Quita el vínculo, encola sus tokens y cierra las sesiones, en una transacción."""
        encoladas: list[RevocacionPendiente] = []
        async with self._uow:
            vinculo = await self._vinculo_bloqueado(aviso)
            if vinculo is None:
                return Resultado.IGNORADO
            user_id = vinculo.user_id
            # Encolada con el vínculo: si la transacción se confirma, no se pierde
            encoladas = await encola_la_revocacion(self._uow, vinculo)
            await self._uow.oauth_accounts.delete(vinculo)
            dispositivos, tokens = await revoca_sus_sesiones(self._uow, user_id)

        logger.info(
            "Apple link removed by notification for account %s; sessions closed: %s devices, "
            "%s tokens",
            user_id,
            dispositivos,
            tokens,
        )
        registra_sin_romper(
            "Apple notification unlink",
            lambda: self._security_audit.log_oauth_account_unlinked(
                provider=OAuthProvider.APPLE,
                user_id=str(user_id),
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
                via="apple_notification",
            ),
        )
        # Lo último: revocar al momento, en su propia sesión (lo que falle, a la cola)
        await self._revocaciones.intenta(encoladas)
        return Resultado.DESVINCULADO

    async def _apunta_el_reenvio(self, aviso: AvisoDeApple) -> Resultado:
        """Apunta en el vínculo si Apple reenvía su correo; idempotente."""
        async with self._uow:
            vinculo = await self._vinculo_bloqueado(aviso)
            if vinculo is None:
                return Resultado.IGNORADO
            if aviso.tipo == TipoDeAvisoDeApple.CORREO_DESACTIVADO:
                cambio = vinculo.desactiva_el_reenvio(aviso.ocurrio or ahora_utc_sin_zona())
            else:
                cambio = vinculo.activa_el_reenvio(aviso.ocurrio)
            if cambio:
                await self._uow.oauth_accounts.save(vinculo)
        return Resultado.APUNTADO
