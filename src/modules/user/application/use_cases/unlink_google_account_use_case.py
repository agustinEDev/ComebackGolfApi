"""
Unlink Google Account Use Case - Application Layer

Caso de uso para desvincular una cuenta de Google de un usuario autenticado.
"""

from src.modules.user.application.dto.oauth_dto import (
    UnlinkGoogleAccountRequestDTO,
    UnlinkGoogleAccountResponseDTO,
)
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.cierra_lo_que_no_se_probo import avisa_de_google
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.application.use_cases.link_google_account_use_case import (
    ReauthenticationRequiredError,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId


class UnlinkGoogleAccountUseCase:
    """
    Desvincula la cuenta de Google de un usuario autenticado.

    Guard: No se permite desvincular si sería su única forma de entrar: sin contraseña ni
    otro proveedor (Apple, ADR-061).
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        *,
        email_service: IEmailService,
        security_audit: ISecurityAuditLogger,
    ):
        self._uow = uow
        # El aviso a la cuenta (BE #753)
        self._email_service = email_service
        # El rastro en el log de seguridad, como al vincular
        self._security_audit = security_audit

    async def execute(
        self, request: UnlinkGoogleAccountRequestDTO, *, reautenticado: bool = False
    ) -> UnlinkGoogleAccountResponseDTO:
        """
        Desvincula cuenta Google del usuario.

        Args:
            request: El usuario autenticado (de JWT) y la red de la petición, para el log
            reautenticado: Si la ruta gastó una marca de /auth/reauthenticate (BE #753; con
                la contraseña o con el código del correo, ADR-061)

        Returns:
            UnlinkGoogleAccountResponseDTO con confirmación

        Raises:
            ReauthenticationRequiredError: Sin la marca de /auth/reauthenticate
            ValueError: Si no tiene cuenta Google vinculada o si es su único método de auth
                (ni contraseña ni otro proveedor)
        """
        # Pide la marca, como vincular (tabla D, Agustín, 8 nov 2026; sin contraseña, la del
        # código del correo, ADR-061): con solo una sesión robada se quitaba el Google del
        # dueño. Antes que nada: el 403 no dice si hay Google vinculado (D4)
        if not reautenticado:
            raise ReauthenticationRequiredError("Reauthenticate first")
        user_id = request.user_id
        uid = UserId(user_id)

        # Lecturas, validaciones, delete y evento en una sola transacción
        async with self._uow:
            # Primero la fila bloqueada: una toma a la vez quita la contraseña, y dos
            # desvinculaciones a la vez no dicen las dos «hecho» (tabla de caminos de
            # #749; CodeRabbit en #752)
            user = await self._uow.users.find_by_id_for_update(uid)
            if not user:
                raise ValueError("User not found")

            # Sus vínculos, ya con la fila bloqueada
            vinculos = await self._uow.oauth_accounts.find_by_user_id(uid)
            oauth_account = next((v for v in vinculos if v.provider == OAuthProvider.GOOGLE), None)
            if not oauth_account:
                raise ValueError("No Google account linked to this user")

            # Que le quede otra forma de entrar: la contraseña u otro proveedor (Apple). Sin
            # contraseña llega aquí con la marca del código del correo (ADR-061)
            otro_proveedor = any(v.provider != OAuthProvider.GOOGLE for v in vinculos)
            if not user.has_password and not otro_proveedor:
                raise ValueError(
                    "Cannot unlink Google account: it is your only authentication method. "
                    "Set a password first."
                )

            # Eliminar OAuth account y guardar el usuario atómicamente
            await self._uow.oauth_accounts.delete(oauth_account)
            await self._uow.users.save(user)

        # Ya guardado, al log con la red: sin él, quitar el Google de otro con una sesión
        # robada no dejaba rastro. Un fallo del log no cambia la respuesta
        registra_sin_romper(
            "Google unlink",
            lambda: self._security_audit.log_oauth_account_unlinked(
                provider=OAuthProvider.GOOGLE,
                user_id=user_id,
                # Los helpers de la ruta dan None sin cabecera válida, y un None tumbaría
                # el evento (revisión): sin red conocida, «unknown», como al vincular
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
            ),
        )

        await avisa_de_google(self._email_service, user, linked=False)

        return UnlinkGoogleAccountResponseDTO(
            message="Google account unlinked successfully",
            provider=OAuthProvider.GOOGLE.value,
        )
