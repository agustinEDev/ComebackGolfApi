"""
Caso de Uso: pedir el código para borrar una cuenta sin contraseña (1 dic 2026).

Una cuenta solo de Google no tiene contraseña con la que confirmar el borrado: recibe un
código de 6 cifras por correo, que vale 15 minutos y se anula al quinto fallo.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.dto.account_deletion_dto import (
    RequestDeletionCodeRequestDTO,
    RequestDeletionCodeResponseDTO,
)
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.exceptions import (
    AccountHasPasswordError,
    AdminCannotDeleteOwnAccountError,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.codigo_de_borrado import (
    genera_el_codigo,
    hash_del_codigo,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.application.concurrencia.bcrypt_executor import run_bcrypt
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)


class DeletionCodeNotSentError(Exception):
    """El proveedor de correo no aceptó el código: no le llegará."""

    error_code = "DELETION_CODE_NOT_SENT"


class RequestAccountDeletionCodeUseCase:
    """Genera el código, guarda su bcrypt y lo manda al correo de la cuenta."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        email_service: IEmailService,
        *,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        """
        Args:
            uow: Unit of Work de usuarios
            email_service: Los correos de la cuenta
            reloj: La hora de ahora, sin zona (los tests la fijan)
        """
        self._uow = uow
        self._email_service = email_service
        self._reloj = reloj

    async def execute(
        self, request: RequestDeletionCodeRequestDTO
    ) -> RequestDeletionCodeResponseDTO:
        """
        Raises:
            UserNotFoundError: si la cuenta ya no existe
            AdminCannotDeleteOwnAccountError: si es administrador
            AccountHasPasswordError: si tiene contraseña (se confirma con ella)
            DeletionCodeNotSentError: si el correo no sale (el código queda guardado)
        """
        user_id = UserId(request.user_id)
        async with self._uow:
            user = await self._uow.users.find_by_id(user_id)
        if user is None:
            raise UserNotFoundError(f"User not found: {request.user_id}")
        if user.is_admin:
            raise AdminCannotDeleteOwnAccountError("Admins cannot delete their own account")
        if user.has_password:
            raise AccountHasPasswordError("This account confirms with its password")

        codigo = genera_el_codigo()
        # Fuera de la transacción: bcrypt tarda (BE #283)
        guardado = await run_bcrypt(hash_del_codigo, codigo)

        async with self._uow:
            bloqueada = await self._uow.users.find_by_id_for_update(user_id)
            if bloqueada is None:
                raise UserNotFoundError(f"User not found: {request.user_id}")
            bloqueada.guarda_el_codigo_de_borrado(guardado, self._reloj())
            await self._uow.users.save(bloqueada)
            destino, nombre = str(bloqueada.email.value), bloqueada.first_name

        try:
            enviado = await self._email_service.send_account_deletion_code(destino, nombre, codigo)
        except Exception as error:
            logger.warning("Account deletion code email failed: %s", type(error).__name__)
            enviado = False
        if not enviado:
            # Sin datos de la cuenta: ni su correo ni su nombre
            logger.warning("Account deletion code email could not be sent")
            raise DeletionCodeNotSentError("The deletion code could not be sent")

        return RequestDeletionCodeResponseDTO(
            message="We have sent a 6-digit code to your email. It is valid for 15 minutes."
        )
