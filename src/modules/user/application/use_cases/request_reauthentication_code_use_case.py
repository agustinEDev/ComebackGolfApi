"""
Caso de Uso: pedir el código para reautenticarse sin contraseña (ADR-061, 3 dic 2026).

Decidido por Agustín: una cuenta sin contraseña (solo Google o Apple) que vincula o
desvincula un proveedor confirma que es suya con un código de 6 cifras que llega a su
correo verificado. Es el mecanismo del código de borrado (ADR-059): su bcrypt, nunca el
código, en la misma casilla de la cuenta, con el propósito dentro del hash (un código de
reautenticarse no borra la cuenta, ni al revés). Vale 10 minutos, se anula al quinto fallo
y sirve una vez. Lo canjea POST /auth/reauthenticate con `code`, que deja la misma marca
que con la contraseña.
"""

import logging
from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.dto.oauth_dto import RequestReauthenticationCodeResponseDTO
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.domain.entities.user import REAUTHENTICATION_CODE_LIFETIME, User
from src.modules.user.domain.errors.user_errors import UserNotFoundError
from src.modules.user.domain.exceptions import AccountHasPasswordError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.codigo_de_borrado import (
    PropositoDelCodigo,
    genera_el_codigo,
    hash_del_codigo,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.application.concurrencia.bcrypt_executor import run_bcrypt
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

MINUTOS_DEL_CODIGO = int(REAUTHENTICATION_CODE_LIFETIME.total_seconds() // 60)


class ReauthenticationNeedsVerifiedEmailError(Exception):
    """El correo de la cuenta no está verificado: el código no probaría nada."""

    error_code = "REAUTHENTICATION_NEEDS_VERIFIED_EMAIL"


class ReauthenticationCodeNotSentError(Exception):
    """El proveedor de correo no aceptó el código: no le llegará."""

    error_code = "REAUTHENTICATION_CODE_NOT_SENT"


class RequestReauthenticationCodeUseCase:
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

    async def execute(self, user_id: str) -> RequestReauthenticationCodeResponseDTO:
        """
        Casos (ADR-061):

        | Cuenta                              | Resultado                                  |
        |-------------------------------------|--------------------------------------------|
        | no existe                           | UserNotFoundError                          |
        | con contraseña                      | AccountHasPasswordError (se usa ella)      |
        | sin contraseña, correo sin verificar| ReauthenticationNeedsVerifiedEmailError    |
        | sin contraseña, verificada          | código guardado (10 min) y enviado         |
        | ... y el correo no sale             | ReauthenticationCodeNotSentError (guardado)|

        Raises:
            UserNotFoundError, AccountHasPasswordError,
            ReauthenticationNeedsVerifiedEmailError, ReauthenticationCodeNotSentError
        """
        uid = UserId(user_id)
        async with self._uow:
            _comprueba(await self._uow.users.find_by_id(uid), user_id)

        codigo = genera_el_codigo()
        # Fuera de la transacción: bcrypt tarda (BE #283)
        guardado = await run_bcrypt(hash_del_codigo, codigo, PropositoDelCodigo.REAUTENTICAR)

        async with self._uow:
            # Otra vez, con la fila bloqueada: un restablecimiento pudo poner contraseña
            bloqueada = _comprueba(await self._uow.users.find_by_id_for_update(uid), user_id)
            bloqueada.guarda_el_codigo_de_borrado(
                guardado, self._reloj(), dura=REAUTHENTICATION_CODE_LIFETIME
            )
            await self._uow.users.save(bloqueada)
            destino, nombre = str(bloqueada.email.value), bloqueada.first_name

        try:
            enviado = await self._email_service.send_reauthentication_code(destino, nombre, codigo)
        except Exception as error:
            logger.warning("Reauthentication code email failed: %s", type(error).__name__)
            enviado = False
        if not enviado:
            # Sin datos de la cuenta: ni su correo ni su nombre, ni el código
            logger.warning("Reauthentication code email could not be sent")
            raise ReauthenticationCodeNotSentError("The reauthentication code could not be sent")

        return RequestReauthenticationCodeResponseDTO(
            message=(
                "We have sent a 6-digit code to your email. "
                f"It is valid for {MINUTOS_DEL_CODIGO} minutes."
            ),
            expires_in=int(REAUTHENTICATION_CODE_LIFETIME.total_seconds()),
        )


def _comprueba(user: User | None, user_id: str) -> User:
    """La cuenta, si existe, sin contraseña y con el correo verificado."""
    if user is None or user.is_anonymized:
        raise UserNotFoundError(f"User not found: {user_id}")
    if user.has_password:
        raise AccountHasPasswordError("This account confirms with its password")
    if not user.email_verified:
        raise ReauthenticationNeedsVerifiedEmailError("Verify your email first")
    return user
