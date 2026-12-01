"""
Caso de Uso: borrar la propia cuenta (1 dic 2026).

Decidido por Agustín: el usuario confirma con su contraseña (o, sin ella, con el código
del correo) y la app decide sola, con la misma regla que el administrador:

- Sin actividad de la que dependan otros: se borra ya, como AdminDeleteUserUseCase.
- Con ella (torneos creados, golpes, partidas rápidas creadas, campos pedidos...): se
  desactiva ya, como AdminSetUserActiveUseCase (sus sesiones, revocadas en la misma
  transacción), y el resto de sus datos se suprime a mano en el plazo de la política de
  privacidad. El buzón de la app recibe el id y los motivos.

Un administrador no puede borrarse: la app se quedaría sin dueño.

Los correos salen después de la base de datos; si fallan, el borrado vale igual.
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol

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
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.application.services.revoca_sus_sesiones import revoca_sus_sesiones
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import (
    InvalidCredentialsError,
    UserNotFoundError,
    UserStillReferencedError,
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

Resultado = Literal["deleted", "deactivated"]


# El motivo cuando el borrado choca con una clave ajena que la regla no conocía
MOTIVO_DEL_CHOQUE = "could not be deleted: other data still refers to the account"


class MotivosDeActividad(Protocol):
    """Lo que impide borrar del todo una cuenta (ActividadDeLaCuenta)."""

    async def motivos_en_la_transaccion_abierta(self, user_id: UserId) -> list[str]: ...


@dataclass(frozen=True)
class _Comprobado:
    """Lo comprobado fuera de la transacción, para volver a mirarlo con la fila bloqueada."""

    contrasena_leida: str | None
    codigo_leido: str | None


@dataclass(frozen=True)
class _Cerrada:
    """Cómo quedó la cuenta y lo que hace falta para los avisos."""

    resultado: Resultado
    destino: str
    nombre: str
    dispositivos: int = 0
    sesiones: int = 0
    motivos: tuple[str, ...] = ()


class DeleteOwnAccountUseCase:
    """Borra o desactiva la cuenta de quien lo pide, según su actividad."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        actividad: MotivosDeActividad,
        *,
        email_service: IEmailService,
        buzon: IBuzonDeLaApp,
        security_audit: ISecurityAuditLogger,
        quick_match_purge: QuickMatchPurge | None = None,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        """
        Args:
            uow: Unit of Work de usuarios (users, user_devices y refresh_tokens)
            actividad: La regla de qué impide borrar (la misma del administrador)
            email_service: Los correos al usuario
            buzon: El buzón de la app, para el aviso al dueño de la app
            security_audit: El log de seguridad
            quick_match_purge: La limpieza de sus partidas rápidas tras borrarla
            reloj: La hora de ahora, sin zona (los tests la fijan)
        """
        self._uow = uow
        self._actividad = actividad
        self._email_service = email_service
        self._buzon = buzon
        self._security_audit = security_audit
        self._quick_match_purge = quick_match_purge
        self._reloj = reloj

    async def execute(self, request: DeleteOwnAccountRequestDTO) -> DeleteOwnAccountResponseDTO:
        """
        Raises:
            UserNotFoundError: si la cuenta ya no existe
            AdminCannotDeleteOwnAccountError: si es administrador (nada cambia)
            ConfirmationMethodMismatchError: si la confirmación no es la de su cuenta
            InvalidCredentialsError: si la contraseña no es la suya (nada cambia)
            InvalidDeletionCodeError: si el código no vale (cuenta un fallo)
        """
        user_id = UserId(request.user_id)
        async with self._uow:
            user = await self._uow.users.find_by_id(user_id)
        if user is None:
            raise UserNotFoundError(f"User not found: {request.user_id}")
        if user.is_admin:
            raise AdminCannotDeleteOwnAccountError("Admins cannot delete their own account")

        comprobado = await self._comprueba(user, request)
        try:
            cerrada = await self._cierra(user_id, comprobado)
        except UserStillReferencedError:
            # Algo la referencia y la regla no lo sabía: se deshizo todo, y se desactiva
            # en vez de responder un 500 (revisión del 1 dic 2026)
            logger.warning("Account deletion hit a foreign key; deactivating instead")
            cerrada = await self._cierra(user_id, comprobado, motivos=[MOTIVO_DEL_CHOQUE])

        self._apunta(user_id, cerrada, request)
        if cerrada.resultado == "deleted":
            await purga_sus_partidas_rapidas(self._quick_match_purge, user_id)
        await self._avisa_al_usuario(cerrada)
        await self._avisa_al_buzon(user_id, cerrada)
        return DeleteOwnAccountResponseDTO(result=cerrada.resultado)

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

    async def _cierra(
        self, user_id: UserId, comprobado: _Comprobado, motivos: list[str] | None = None
    ) -> _Cerrada:
        """
        Con la fila bloqueada: vuelve a mirar lo comprobado (la contraseña no cambió, el
        código sigue siendo ese y se gasta), lee la actividad en la misma transacción y
        borra o desactiva. Con `motivos`, desactiva sin mirar (el borrado ya chocó).

        Raises:
            UserStillReferencedError: si el borrado choca con una clave ajena (se deshace)
        """
        async with self._uow:
            user = await self._uow.users.find_by_id_for_update(user_id)
            if user is None:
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

            # Lo que hace falta para los correos, antes de borrarla
            destino, nombre = str(user.email.value), user.first_name
            # Con la fila bloqueada: lo que se apuntara mientras se comprobaba, cuenta
            if motivos is None:
                motivos = await self._actividad.motivos_en_la_transaccion_abierta(user_id)
            if motivos:
                user.deactivate()
                # La supresión pendiente, en la cuenta: no depende de que llegue el aviso
                user.apunta_la_baja_pedida(self._reloj())
                dispositivos, sesiones = await revoca_sus_sesiones(self._uow, user_id)
                await self._uow.users.save(user)
                return _Cerrada(
                    "deactivated", destino, nombre, dispositivos, sesiones, tuple(motivos)
                )

            # El borrado, ya enviado: una clave ajena salta aquí, dentro del bloque
            await self._uow.users.delete_by_id_now(user_id)
            return _Cerrada("deleted", destino, nombre)

    def _apunta(
        self, user_id: UserId, cerrada: _Cerrada, request: DeleteOwnAccountRequestDTO
    ) -> None:
        """Al log de seguridad, ya hecho: si el log falla, el cierre vale igual."""
        registra_sin_romper(
            "Account deletion by owner",
            lambda: self._security_audit.log_account_deleted_by_owner(
                user_id=str(user_id),
                outcome=cerrada.resultado,
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
                devices_revoked=cerrada.dispositivos,
                tokens_revoked=cerrada.sesiones,
            ),
        )

    async def _avisa_al_usuario(self, cerrada: _Cerrada) -> None:
        """El correo de cuenta borrada o desactivada; si no sale, solo un aviso sin datos."""
        envia = (
            self._email_service.send_account_deleted_notice
            if cerrada.resultado == "deleted"
            else self._email_service.send_account_deactivated_notice
        )
        try:
            enviado = await envia(cerrada.destino, cerrada.nombre)
        except Exception as error:
            logger.warning("Account closure email failed: %s", type(error).__name__)
            return
        if not enviado:
            logger.warning("Account closure email could not be sent")

    async def _avisa_al_buzon(self, user_id: UserId, cerrada: _Cerrada) -> None:
        """
        El aviso al buzón de la app: el id y, si quedó desactivada, los motivos. Borrada,
        sin «Responder a»: no queda su correo en el buzón. Si no sale, ERROR (Sentry) con
        el id, que no es un dato personal a la vista, y nunca su correo ni su nombre.
        """
        if cerrada.resultado == "deleted":
            asunto = "[Cuenta] Account deleted by its owner"
            texto = (
                f"Cuenta: {user_id}\n"
                "Resultado: borrada por su dueño (sin actividad de la que dependan otros).\n"
                "No queda nada que hacer.\n"
            )
            responder_a = None
        else:
            asunto = "[Cuenta] Account deactivated by its owner: finish the suppression"
            lineas = "\n".join(f"- {motivo}" for motivo in cerrada.motivos)
            texto = (
                f"Cuenta: {user_id}\n"
                "Resultado: desactivada por su dueño, con sus sesiones cerradas.\n"
                "Tiene actividad de la que dependen otros:\n"
                f"{lineas}\n\n"
                "Falta suprimir a mano el resto de sus datos personales en el plazo de la "
                "política de privacidad (un mes). La cuenta lo tiene apuntado en "
                "deletion_requested_at.\n"
            )
            responder_a = cerrada.destino
        try:
            enviado = await self._buzon.send(subject=asunto, text=texto, reply_to=responder_a)
        except Exception as error:
            logger.error(
                "Account closure notice for account %s failed: %s", user_id, type(error).__name__
            )
            return
        if not enviado:
            logger.error("Account closure notice for account %s could not be sent", user_id)
