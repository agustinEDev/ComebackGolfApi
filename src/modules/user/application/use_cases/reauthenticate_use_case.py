"""
Reauthenticate Use Case - Application Layer

Comprueba que quien ya tiene sesión es el dueño, antes de algo sensible como vincular o
desvincular un proveedor (BE #753, punto 2): con solo la sesión, una robada podía añadir
un Google que sobrevive a restablecer la contraseña.

- Con contraseña: la contraseña actual.
- Sin contraseña (solo Google o Apple; ADR-061, 3 dic 2026): el código de 6 cifras que
  le llegó al correo (POST /auth/reauthenticate/code), una sola vez.

La marca la emite la ruta, la misma en los dos casos.
"""

from collections.abc import Callable
from datetime import datetime

from src.modules.user.application.dto.oauth_dto import ReauthenticateRequestDTO
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.errors.user_errors import InvalidCredentialsError, UserNotFoundError
from src.modules.user.domain.exceptions import AccountHasPasswordError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.codigo_de_borrado import (
    PropositoDelCodigo,
    codigo_casa,
)
from src.modules.user.domain.value_objects.user_id import UserId
from src.shared.application.concurrencia.bcrypt_executor import run_bcrypt
from src.shared.domain.services.instante_utc import ahora_utc_sin_zona


class AccountWithoutPasswordError(ValueError):
    """La cuenta no tiene contraseña (solo un proveedor): se confirma con el código."""


class InvalidReauthenticationCodeError(Exception):
    """El código no es, ha caducado, ya se usó, es de otro propósito o se anuló al quinto
    fallo (ADR-061)."""

    error_code = "INVALID_REAUTHENTICATION_CODE"


class ReauthenticateUseCase:
    """
    La contraseña actual, o el código del correo, de la cuenta con sesión, comprobados. No
    devuelve nada: la marca que deja la emite la ruta, que es quien pone cookies.
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        *,
        security_audit: ISecurityAuditLogger,
        reloj: Callable[[], datetime] = ahora_utc_sin_zona,
    ):
        self._uow = uow
        self._security_audit = security_audit
        self._reloj = reloj

    async def execute(self, request: ReauthenticateRequestDTO, user_id: str) -> None:
        """
        Casos (ADR-061):

        | Cuenta          | Llega      | Resultado                                         |
        |-----------------|------------|---------------------------------------------------|
        | no existe       | cualquiera | UserNotFoundError                                 |
        | con contraseña  | password   | bien: nada; mal: InvalidCredentialsError (al log) |
        | con contraseña  | code       | AccountHasPasswordError                           |
        | sin contraseña  | password   | AccountWithoutPasswordError                       |
        | sin contraseña  | code       | bien: se gasta; mal: un fallo más y               |
        |                 |            | InvalidReauthenticationCodeError (al log)         |

        Raises:
            UserNotFoundError, InvalidCredentialsError, AccountHasPasswordError,
            AccountWithoutPasswordError, InvalidReauthenticationCodeError
        """
        async with self._uow:
            user = await self._uow.users.find_by_id(UserId(user_id))
        if user is None or user.is_anonymized:
            raise UserNotFoundError(f"User not found: {user_id}")
        if request.code is not None:
            await self._con_el_codigo(user, request, user_id)
            return
        if not user.has_password:
            raise AccountWithoutPasswordError("This account has no password")
        # Fuera de la transacción: bcrypt tarda (BE #283)
        if not await run_bcrypt(user.verify_password, request.password or ""):
            self._al_log(request, user_id, "wrong_current_password")
            raise InvalidCredentialsError("Current password is incorrect")

    async def _con_el_codigo(
        self, user: User, request: ReauthenticateRequestDTO, user_id: str
    ) -> None:
        """El código, comprobado fuera de la transacción y gastado con la fila bloqueada."""
        if user.has_password:
            raise AccountHasPasswordError("This account confirms with its password")
        vigente = user.codigo_de_reautenticacion_vigente(self._reloj())
        if vigente is None:
            self._al_log(request, user_id, "wrong_reauthentication_code")
            raise InvalidReauthenticationCodeError("No valid reauthentication code")
        if not await run_bcrypt(
            codigo_casa, request.code or "", vigente, PropositoDelCodigo.REAUTENTICAR
        ):
            await self._apunta_el_fallo(user.id, vigente)
            self._al_log(request, user_id, "wrong_reauthentication_code")
            raise InvalidReauthenticationCodeError("Wrong reauthentication code")

        async with self._uow:
            bloqueada = await self._uow.users.find_by_id_for_update(user.id)
            if bloqueada is None or bloqueada.is_anonymized:
                raise UserNotFoundError(f"User not found: {user_id}")
            if bloqueada.has_password:
                # Puso contraseña entre la comprobación y el bloqueo: ahora se usa ella, y
                # el código no se gasta
                raise AccountHasPasswordError("This account confirms with its password")
            if not bloqueada.gasta_el_codigo_de_reautenticacion(vigente, self._reloj()):
                # Se gastó o se pidió otro entretanto: una sola vez
                raise InvalidReauthenticationCodeError("Code already used or replaced")
            await self._uow.users.save(bloqueada)

    async def _apunta_el_fallo(self, user_id: UserId, comprobado: str) -> None:
        """Un fallo más con ese código, guardado aunque la petición se rechace."""
        async with self._uow:
            bloqueada = await self._uow.users.find_by_id_for_update(user_id)
            if bloqueada is not None:
                bloqueada.apunta_un_fallo_del_codigo_de_reautenticacion(comprobado)
                await self._uow.users.save(bloqueada)

    def _al_log(self, request: ReauthenticateRequestDTO, user_id: str, motivo: str) -> None:
        """Al log, como un fallo de Seguridad: cada intento prueba una contraseña o un código."""
        registra_sin_romper(
            "Reauthenticate",
            lambda: self._security_audit.log_security_change_failed(
                user_id=user_id,
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
                reason=motivo,
            ),
        )
