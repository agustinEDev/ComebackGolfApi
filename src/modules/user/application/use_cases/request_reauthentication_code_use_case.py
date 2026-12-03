"""
Caso de Uso: pedir el código para reautenticarse sin contraseña (ADR-061, 3 dic 2026).

Decidido por Agustín: una cuenta sin contraseña (solo Google o Apple) que vincula o
desvincula un proveedor confirma que es suya con un código de 6 cifras que llega a su
correo verificado. Es el mecanismo del código de borrado (ADR-059), en su PROPIA casilla
(`reauth_code_*`): su bcrypt con el propósito dentro, nunca el código. Vale 10 minutos, se
anula al quinto fallo y sirve una vez. Se manda y se guarda con la fila de la cuenta
bloqueada (el último guardado es el último enviado), y solo si el correo salió: si no, sigue
el de antes. Si Apple dejó de reenviar el correo de reenvío que es el de la cuenta, no se
manda (no llegaría). Lo canjea POST /auth/reauthenticate con `code`, que deja la misma
marca que con la contraseña.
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
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.application.concurrencia.bcrypt_executor import run_bcrypt
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona

logger = logging.getLogger(__name__)

MINUTOS_DEL_CODIGO = int(REAUTHENTICATION_CODE_LIFETIME.total_seconds() // 60)


class ReauthenticationNeedsVerifiedEmailError(Exception):
    """El correo de la cuenta no está verificado: el código no probaría nada."""

    error_code = "REAUTHENTICATION_NEEDS_VERIFIED_EMAIL"


class ReauthenticationEmailUnreachableError(Exception):
    """El correo de la cuenta es uno de reenvío de Apple con el reenvío desactivado: el
    código no llegaría (ADR-062)."""

    error_code = "REAUTHENTICATION_EMAIL_UNREACHABLE"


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
        | su correo es un reenvío de Apple     | ReauthenticationEmailUnreachableError;     |
        | con el reenvío desactivado          | nada enviado ni guardado                   |
        | sin contraseña, verificada          | enviado, y luego guardado (10 min)         |
        | ... y el correo no sale             | ReauthenticationCodeNotSentError; sigue el |
        |                                     | código de antes                            |

        Raises:
            UserNotFoundError, AccountHasPasswordError,
            ReauthenticationNeedsVerifiedEmailError, ReauthenticationEmailUnreachableError,
            ReauthenticationCodeNotSentError
        """
        uid = UserId(user_id)
        async with self._uow:
            user = _comprueba(await self._uow.users.find_by_id(uid), user_id)
            await self._comprueba_que_llega(user)

        codigo = genera_el_codigo()
        # Fuera de la transacción: bcrypt tarda (BE #283)
        guardado = await run_bcrypt(hash_del_codigo, codigo, PropositoDelCodigo.REAUTENTICAR)

        async with self._uow:
            # Con la fila bloqueada mientras sale el correo y se guarda: dos peticiones a la
            # vez van una tras otra, y el código guardado es el último enviado. Otra vez las
            # comprobaciones: un restablecimiento pudo poner contraseña
            bloqueada = _comprueba(await self._uow.users.find_by_id_for_update(uid), user_id)
            await self._comprueba_que_llega(bloqueada)
            # Primero el correo: si no sale, la excepción deshace la transacción y el código
            # de antes sigue valiendo
            await self._manda(str(bloqueada.email.value), bloqueada.first_name, codigo)
            bloqueada.guarda_el_codigo_de_reautenticacion(guardado, self._reloj())
            await self._uow.users.save(bloqueada)

        return RequestReauthenticationCodeResponseDTO(
            message=(
                "We have sent a 6-digit code to your email. "
                f"It is valid for {MINUTOS_DEL_CODIGO} minutes."
            ),
            expires_in=int(REAUTHENTICATION_CODE_LIFETIME.total_seconds()),
        )

    async def _comprueba_que_llega(self, user: User) -> None:
        """Si su correo es el de reenvío de un Apple con el reenvío desactivado, no llegaría."""
        correo = str(user.email.value).lower()
        for vinculo in await self._uow.oauth_accounts.find_by_user_id(user.id):
            if (
                vinculo.provider == OAuthProvider.APPLE
                and vinculo.email_relay_disabled_at is not None
                and vinculo.provider_email.lower() == correo
            ):
                raise ReauthenticationEmailUnreachableError("Apple is not forwarding this email")

    async def _manda(self, destino: str, nombre: str, codigo: str) -> None:
        """El correo con el código; si no sale, ReauthenticationCodeNotSentError."""
        try:
            enviado = await self._email_service.send_reauthentication_code(destino, nombre, codigo)
        except Exception as error:
            logger.warning("Reauthentication code email failed: %s", type(error).__name__)
            enviado = False
        if not enviado:
            # Sin datos de la cuenta: ni su correo ni su nombre, ni el código
            logger.warning("Reauthentication code email could not be sent")
            raise ReauthenticationCodeNotSentError("The reauthentication code could not be sent")


def _comprueba(user: User | None, user_id: str) -> User:
    """La cuenta, si existe, sin contraseña y con el correo verificado."""
    if user is None or user.is_anonymized:
        raise UserNotFoundError(f"User not found: {user_id}")
    if user.has_password:
        raise AccountHasPasswordError("This account confirms with its password")
    if not user.email_verified:
        raise ReauthenticationNeedsVerifiedEmailError("Verify your email first")
    return user
