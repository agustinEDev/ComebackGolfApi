"""
Caso de Uso: atender un aviso de servidor a servidor de Apple (ADR-062, 3 dic 2026).

Decidido por Agustín:

- `consent-revoked` (retiró el permiso a la app), y `account-delete` (borró su Apple ID) de
  una cuenta que tiene otra forma de entrar: se quita ESE vínculo de Apple, se encolan sus
  tokens para revocarlos y se cierran las sesiones de la cuenta, y se le avisa por correo
  de cómo volver a entrar. Si Apple era su única forma de entrar tras un `consent-revoked`,
  la cuenta sigue: la recupera con «¿Olvidaste tu contraseña?», que le pone una.
- `account-delete` de una cuenta que SOLO entraba con Apple: se borra como cuando la borra
  su dueño (ADR-059), sin el correo de Apple quitado (lleva el de cuenta eliminada). Si
  algo en juego la retiene, se quita el vínculo, se cierran las sesiones y queda pendiente:
  se borra sola cuando nada la retenga (BorradoPorApple).
- `email-disabled` / `email-enabled`: se apunta en el vínculo si Apple reenvía su correo
  de reenvío, con la hora del evento: uno anterior al último apuntado no cambia nada.
- Idempotente: el mismo aviso dos veces deja lo mismo. Un aviso anterior al vínculo (un
  reenvío viejo, o el de un vínculo que ya se quitó y se volvió a hacer) no le toca.
- Un `sub` sin vínculo o un tipo desconocido: se acepta y no se hace nada.

Nunca va al log el `sub` ni el correo.
"""

import logging
from dataclasses import dataclass
from enum import StrEnum

from src.modules.user.application.dto.apple_dto import (
    HandleAppleNotificationRequestDTO,
    HandleAppleNotificationResponseDTO,
)
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.notificaciones_de_apple_port import (
    AvisoDeApple,
    ILectorDeAvisosDeApple,
    TipoDeAvisoDeApple,
)
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.borrado_por_apple import (
    BorradoPorApple,
    solo_entra_con_apple,
)
from src.modules.user.application.services.encola_la_revocacion import encola_la_revocacion
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.application.services.remata_el_borrado import CuentaBorrada
from src.modules.user.application.services.revoca_sus_sesiones import revoca_sus_sesiones
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

_QUITAN_EL_VINCULO = frozenset(
    {TipoDeAvisoDeApple.PERMISO_RETIRADO, TipoDeAvisoDeApple.CUENTA_BORRADA}
)


class Resultado(StrEnum):
    """Qué se hizo con un aviso válido."""

    BORRADA = "deleted"
    PENDIENTE = "deletion_pending"
    DESVINCULADO = "unlinked"
    APUNTADO = "recorded"
    IGNORADO = "ignored"


@dataclass(frozen=True)
class _Quitado:
    """Lo que queda tras quitar el vínculo, para el log, el correo y Apple."""

    user_id: UserId
    destino: str
    nombre: str
    tiene_contrasena: bool
    tiene_google: bool
    encoladas: tuple[RevocacionPendiente, ...]
    pendiente: bool


def _llega_tarde(aviso: AvisoDeApple, vinculo: UserOAuthAccount) -> bool:
    """
    Si el evento pasó antes de hacerse el vínculo: no es de este vínculo. Apple da la hora
    en segundos enteros y el vínculo la guarda con microsegundos: se compara con el segundo
    del vínculo, así un evento de ese mismo segundo cuenta, y uno de antes, no.
    """
    return aviso.ocurrio < vinculo.created_at.replace(microsecond=0)


class HandleAppleNotificationUseCase:
    """Atiende un aviso de Apple ya recibido."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        lector: ILectorDeAvisosDeApple,
        revocaciones: IntentaLasRevocaciones,
        borrado: BorradoPorApple,
        *,
        email_service: IEmailService,
        security_audit: ISecurityAuditLogger,
    ):
        """
        Args:
            uow: Unit of Work de usuarios
            lector: Comprueba el JWT del aviso
            revocaciones: Revoca ya, tras confirmar, los tokens encolados
            borrado: El borrado de la cuenta que solo entraba con Apple
            email_service: El aviso de Apple quitado
            security_audit: El log de seguridad
        """
        self._uow = uow
        self._lector = lector
        self._revocaciones = revocaciones
        self._borrado = borrado
        self._email_service = email_service
        self._security_audit = security_audit

    async def execute(
        self, request: HandleAppleNotificationRequestDTO
    ) -> HandleAppleNotificationResponseDTO:
        """
        Casos (ADR-062):

        | Aviso            | Cuenta del `sub`                      | Resultado          |
        |------------------|---------------------------------------|--------------------|
        | no vale          | -                                     | excepción          |
        | tipo desconocido | cualquiera                            | ignored            |
        | conocido         | sin vínculo, o vínculo posterior      | ignored            |
        | consent-revoked  | con vínculo                           | unlinked + correo  |
        | account-delete   | con otra forma de entrar              | unlinked + correo  |
        | account-delete   | solo Apple, nada la retiene           | deleted (ADR-059)  |
        | account-delete   | solo Apple, algo la retiene           | deletion_pending:  |
        |                  |                                       | unlinked, sin correo|
        | email-*          | con vínculo                           | recorded           |

        Raises:
            AvisoDeAppleInvalidoError: Si el aviso no es de Apple o no vale
        """
        aviso = await self._lector.lee(request.payload)
        if aviso.tipo is None:
            resultado = Resultado.IGNORADO
        elif aviso.tipo in _QUITAN_EL_VINCULO:
            resultado = await self._quita_apple(aviso, request)
        else:
            resultado = await self._apunta_el_reenvio(aviso)
        # El tipo y qué se hizo; nunca el `sub` ni el correo
        logger.info(
            "Apple notification %s: %s",
            aviso.tipo.value if aviso.tipo else "unknown",
            resultado.value,
        )
        return HandleAppleNotificationResponseDTO(result=resultado.value)

    async def _bloqueados(self, aviso: AvisoDeApple) -> tuple[User, UserOAuthAccount] | None:
        """
        Dentro de la transacción abierta: la cuenta y el vínculo de Apple de ese `sub`,
        bloqueados en ese orden (el del ADR-059), el vínculo leído otra vez tras bloquear;
        None si no hay, o si es posterior al evento.
        """
        vinculo = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
            OAuthProvider.APPLE, aviso.subject
        )
        if vinculo is None or _llega_tarde(aviso, vinculo):
            return None
        user = await self._uow.users.find_by_id_for_update(vinculo.user_id)
        if user is None:
            return None
        bloqueado = await self._uow.oauth_accounts.find_by_id_for_update(vinculo.id)
        # Otro aviso igual, a la vez, pudo quitarlo mientras se esperaba al bloqueo
        if bloqueado is None or _llega_tarde(aviso, bloqueado):
            return None
        return user, bloqueado

    async def _quita_apple(
        self, aviso: AvisoDeApple, request: HandleAppleNotificationRequestDTO
    ) -> Resultado:
        """Borra la cuenta (si toca) o quita el vínculo, en una transacción; luego, el resto."""
        hecho: CuentaBorrada | _Quitado | None = None
        async with self._uow:
            bloqueados = await self._bloqueados(aviso)
            if bloqueados is None:
                return Resultado.IGNORADO
            user, vinculo = bloqueados
            vinculos = await self._uow.oauth_accounts.find_by_user_id(user.id)
            borrar = (
                aviso.tipo == TipoDeAvisoDeApple.CUENTA_BORRADA
                and not user.is_admin
                and solo_entra_con_apple(user, vinculos)
            )
            if borrar:
                hecho = await self._borrado.en_la_transaccion_abierta(self._uow, user)
            if hecho is None:
                hecho = await self._quita_el_vinculo(user, vinculo, vinculos, pendiente=borrar)

        if isinstance(hecho, CuentaBorrada):
            await self._borrado.remata(
                hecho, ip_address=request.ip_address, user_agent=request.user_agent
            )
            return Resultado.BORRADA
        await self._remata_el_quitado(hecho, request)
        return Resultado.PENDIENTE if hecho.pendiente else Resultado.DESVINCULADO

    async def _quita_el_vinculo(
        self,
        user: User,
        vinculo: UserOAuthAccount,
        vinculos: list[UserOAuthAccount],
        *,
        pendiente: bool,
    ) -> _Quitado:
        """Encola sus tokens, quita el vínculo y cierra las sesiones; si toca, pendiente."""
        # Encolada con el vínculo: si la transacción se confirma, no se pierde
        encoladas = await encola_la_revocacion(self._uow, vinculo)
        await self._uow.oauth_accounts.delete(vinculo)
        dispositivos, tokens = await revoca_sus_sesiones(self._uow, user.id)
        if pendiente:
            user.apunta_el_borrado_de_apple(ahora_utc_sin_zona())
            await self._uow.users.save(user)
        logger.info(
            "Apple link removed by notification for account %s; sessions closed: %s devices, "
            "%s tokens; deletion pending: %s",
            user.id,
            dispositivos,
            tokens,
            pendiente,
        )
        return _Quitado(
            user_id=user.id,
            destino=str(user.email.value),
            nombre=user.first_name,
            tiene_contrasena=user.has_password,
            tiene_google=any(v.provider == OAuthProvider.GOOGLE for v in vinculos),
            encoladas=tuple(encoladas),
            pendiente=pendiente,
        )

    async def _remata_el_quitado(
        self, quitado: _Quitado, request: HandleAppleNotificationRequestDTO
    ) -> None:
        """Ya confirmado: al log de seguridad, el correo (salvo pendiente) y Apple."""
        registra_sin_romper(
            "Apple notification unlink",
            lambda: self._security_audit.log_oauth_account_unlinked(
                provider=OAuthProvider.APPLE,
                user_id=str(quitado.user_id),
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
                via="apple_notification",
            ),
        )
        if not quitado.pendiente:
            await self._avisa(quitado)
        # Lo último: revocar al momento, en su propia sesión (lo que falle, a la cola)
        await self._revocaciones.intenta(quitado.encoladas)

    async def _avisa(self, quitado: _Quitado) -> None:
        """El correo de Apple quitado y cómo volver a entrar; si no sale, solo un aviso."""
        try:
            enviado = await self._email_service.send_apple_sign_in_stopped_notice(
                quitado.destino,
                quitado.nombre,
                has_password=quitado.tiene_contrasena,
                has_google=quitado.tiene_google,
            )
        except Exception as error:
            logger.warning("Apple sign-in stopped email failed: %s", type(error).__name__)
            return
        if not enviado:
            logger.warning("Apple sign-in stopped email could not be sent")

    async def _apunta_el_reenvio(self, aviso: AvisoDeApple) -> Resultado:
        """Apunta en el vínculo si Apple reenvía su correo; idempotente."""
        async with self._uow:
            bloqueados = await self._bloqueados(aviso)
            if bloqueados is None:
                return Resultado.IGNORADO
            _, vinculo = bloqueados
            if vinculo.apunta_el_reenvio(
                desactivado=aviso.tipo == TipoDeAvisoDeApple.CORREO_DESACTIVADO,
                cuando=aviso.ocurrio,
            ):
                await self._uow.oauth_accounts.save(vinculo)
        return Resultado.APUNTADO
