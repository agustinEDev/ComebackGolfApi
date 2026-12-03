"""
Caso de Uso: borrar la propia cuenta (1 dic 2026; anonimizada desde el 2 dic 2026).

Decidido por Agustín: el usuario confirma con su contraseña (o, sin ella, con el código
del correo) y la cuenta se borra, que es anonimizarla (`AnonimizaLaCuenta`, la misma
regla que el administrador): «Jugador eliminado», sin datos personales, con lo jugado con
los demás intacto. Solo se rechaza mientras esté en algo que sigue en juego (409 con la
lista de qué).

Un administrador no puede borrarse: la app se quedaría sin dueño.

Los correos salen después de la base de datos; si fallan, el borrado vale igual.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from src.modules.user.application.dto.account_deletion_dto import (
    DeleteOwnAccountRequestDTO,
    DeleteOwnAccountResponseDTO,
)
from src.modules.user.application.ports.buzon_de_la_app_port import IBuzonDeLaApp
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.actividad_de_la_cuenta import (
    QuickMatchPurge,
    purga_sus_partidas_rapidas,
)
from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.revocacion_pendiente import RevocacionPendiente
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import (
    InvalidCredentialsError,
    UserNotFoundError,
)
from src.modules.user.domain.exceptions import (
    AdminCannotDeleteOwnAccountError,
    ConfirmationMethodMismatchError,
    InvalidDeletionCodeError,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.codigo_de_borrado import codigo_casa
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.application.concurrencia.bcrypt_executor import run_bcrypt
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Comprobado:
    """Lo comprobado fuera de la transacción, para volver a mirarlo con la fila bloqueada."""

    contrasena_leida: str | None
    codigo_leido: str | None


@dataclass(frozen=True)
class _Borrada:
    """Lo que hace falta para los avisos, leído antes de anonimizarla."""

    destino: str
    nombre: str
    borradas: Mapping[str, int]
    # Los tokens de Apple encolados, para revocarlos ya confirmado el borrado (ADR-060)
    encoladas: tuple[RevocacionPendiente, ...] = ()


class DeleteOwnAccountUseCase:
    """Borra (anonimiza) la cuenta de quien lo pide, si nada en juego la retiene."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        anonimiza: AnonimizaLaCuenta,
        *,
        email_service: IEmailService,
        buzon: IBuzonDeLaApp,
        security_audit: ISecurityAuditLogger,
        quick_match_purge: QuickMatchPurge | None = None,
        revocaciones: IntentaLasRevocaciones | None = None,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        """
        Args:
            uow: Unit of Work de usuarios
            anonimiza: La regla común de los dos borrados (lo que la retiene y el borrado)
            email_service: Los correos al usuario
            buzon: El buzón de la app, para el aviso al dueño de la app
            security_audit: El log de seguridad
            quick_match_purge: La limpieza de sus partidas rápidas tras borrarla
            revocaciones: Revoca ya, tras el borrado, los tokens de Apple encolados
            reloj: La hora de ahora, sin zona (los tests la fijan)
        """
        self._uow = uow
        self._anonimiza = anonimiza
        self._email_service = email_service
        self._buzon = buzon
        self._security_audit = security_audit
        self._quick_match_purge = quick_match_purge
        self._revocaciones = revocaciones
        self._reloj = reloj

    async def execute(self, request: DeleteOwnAccountRequestDTO) -> DeleteOwnAccountResponseDTO:
        """
        Raises:
            UserNotFoundError: si la cuenta ya no existe (o ya está anonimizada)
            AdminCannotDeleteOwnAccountError: si es administrador (nada cambia)
            ConfirmationMethodMismatchError: si la confirmación no es la de su cuenta
            InvalidCredentialsError: si la contraseña no es la suya (nada cambia)
            InvalidDeletionCodeError: si el código no vale (cuenta un fallo)
            AccountInActiveCompetitionError: si está en algo que sigue en juego (nada
                cambia, ni sale ningún correo)
        """
        user_id = UserId(request.user_id)
        async with self._uow:
            user = await self._uow.users.find_by_id(user_id)
        if user is None or user.is_anonymized:
            raise UserNotFoundError(f"User not found: {request.user_id}")
        if user.is_admin:
            raise AdminCannotDeleteOwnAccountError("Admins cannot delete their own account")

        comprobado = await self._comprueba(user, request)
        borrada = await self._borra(user_id, comprobado)

        self._apunta(user_id, borrada, request)
        await purga_sus_partidas_rapidas(self._quick_match_purge, user_id)
        await self._avisa_al_usuario(borrada)
        await self._avisa_al_buzon(user_id)
        # Lo último: Apple, en su propia sesión y lo mejor posible (lo que falle, a la cola)
        if self._revocaciones is not None:
            await self._revocaciones.intenta(borrada.encoladas)
        return DeleteOwnAccountResponseDTO(result="deleted")

    async def _comprueba(self, user: User, request: DeleteOwnAccountRequestDTO) -> _Comprobado:
        """La contraseña o el código, fuera de la transacción (bcrypt tarda, BE #283)."""
        if user.has_password:
            if request.password is None or request.code is not None:
                raise ConfirmationMethodMismatchError("This account confirms with its password")
            leida = user.password.hashed_value if user.password else None
            if not await run_bcrypt(user.verify_password, request.password):
                registra_sin_romper(
                    "Account deletion",
                    lambda: self._security_audit.log_security_change_failed(
                        user_id=str(user.id),
                        ip_address=request.ip_address or "unknown",
                        user_agent=request.user_agent or "unknown",
                        reason="wrong_current_password",
                    ),
                )
                raise InvalidCredentialsError("Current password is incorrect")
            return _Comprobado(contrasena_leida=leida, codigo_leido=None)

        if request.code is None or request.password is not None:
            raise ConfirmationMethodMismatchError("This account confirms with an emailed code")
        vigente = user.codigo_de_borrado_vigente(self._reloj())
        if vigente is None:
            raise InvalidDeletionCodeError("No valid deletion code")
        if not await run_bcrypt(codigo_casa, request.code, vigente):
            await self._apunta_el_fallo(user.id, vigente)
            raise InvalidDeletionCodeError("Wrong deletion code")
        return _Comprobado(contrasena_leida=None, codigo_leido=vigente)

    async def _apunta_el_fallo(self, user_id: UserId, comprobado: str) -> None:
        """Un fallo más con ese código, guardado aunque la petición se rechace."""
        async with self._uow:
            bloqueada = await self._uow.users.find_by_id_for_update(user_id)
            if bloqueada is not None:
                bloqueada.apunta_un_fallo_del_codigo(comprobado)
                await self._uow.users.save(bloqueada)

    async def _borra(self, user_id: UserId, comprobado: _Comprobado) -> _Borrada:
        """
        Con la fila bloqueada: vuelve a mirar lo comprobado (la contraseña no cambió, el
        código sigue siendo ese, y se gasta), lee lo que la retiene en la misma transacción
        y la anonimiza. Un 409 deshace la transacción entera: el código no se gasta.
        """
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(user_id)
            if user is None or user.is_anonymized:
                raise UserNotFoundError(f"User not found: {user_id}")
            if user.is_admin:
                raise AdminCannotDeleteOwnAccountError("Admins cannot delete their own account")
            if comprobado.codigo_leido is None:
                actual = user.password.hashed_value if user.password else None
                if actual != comprobado.contrasena_leida:
                    # Cambió mientras se comprobaba: la comprobada ya no es la suya
                    raise InvalidCredentialsError("Current password is incorrect")
            elif user.has_password:
                # Puso contraseña entre la comprobación y el bloqueo (un restablecimiento):
                # ahora se confirma con ella, y el código no se gasta
                raise ConfirmationMethodMismatchError("This account confirms with its password")
            elif not user.gasta_el_codigo_de_borrado(comprobado.codigo_leido, self._reloj()):
                raise InvalidDeletionCodeError("Deletion code already used or replaced")

            # Lo que hace falta para el correo, antes de que deje de estar
            destino, nombre = str(user.email.value), user.first_name
            encoladas: list[RevocacionPendiente] = []
            borradas = await self._anonimiza.en_la_transaccion_abierta(
                self._uow, user, self._reloj(), encoladas=encoladas
            )
            return _Borrada(destino, nombre, borradas, tuple(encoladas))

    def _apunta(
        self, user_id: UserId, borrada: _Borrada, request: DeleteOwnAccountRequestDTO
    ) -> None:
        """Al log de seguridad, ya hecho: si el log falla, el borrado vale igual."""
        logger.info(
            "Account %s anonymized by its owner; rows removed: %s",
            user_id,
            dict(borrada.borradas),
        )
        registra_sin_romper(
            "Account deletion by owner",
            lambda: self._security_audit.log_account_deleted_by_owner(
                user_id=str(user_id),
                outcome="deleted",
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
                devices_revoked=borrada.borradas.get("user_devices", 0),
                tokens_revoked=borrada.borradas.get("refresh_tokens", 0),
            ),
        )

    async def _avisa_al_usuario(self, borrada: _Borrada) -> None:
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

    async def _avisa_al_buzon(self, user_id: UserId) -> None:
        """
        El aviso al buzón de la app: el id y «anonimizada», sin «Responder a» (su correo
        ya no está). Si no sale, ERROR (Sentry) con el id, que no es un dato personal a la
        vista, y nunca su correo ni su nombre.
        """
        texto = (
            f"Cuenta: {user_id}\nResultado: anonimizada por su dueño. No queda nada que hacer.\n"
        )
        try:
            enviado = await self._buzon.send(
                subject="[Cuenta] Account deleted by its owner", text=texto, reply_to=None
            )
        except Exception as error:
            logger.error(
                "Account deletion notice for account %s failed: %s", user_id, type(error).__name__
            )
            return
        if not enviado:
            logger.error("Account deletion notice for account %s could not be sent", user_id)
