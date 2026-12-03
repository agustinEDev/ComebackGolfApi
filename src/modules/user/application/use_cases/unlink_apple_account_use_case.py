"""
Unlink Apple Account Use Case - Application Layer (ADR-060)

Desvincular Apple: con contraseña, la recién confirmada (la marca de
/auth/reauthenticate) antes que nada, como vincular; sin contraseña no hay qué confirmar.
Y otra forma de entrar (contraseña u otro proveedor). En la misma transacción que quita el
vínculo se encola la revocación de su refresh token; lo último de todo, tras el log y el
aviso, se intenta revocar al momento (lo que falle, a la cola).
"""

from src.modules.user.application.dto.apple_dto import (
    UnlinkAppleAccountRequestDTO,
    UnlinkAppleAccountResponseDTO,
)
from src.modules.user.application.exceptions import ReauthenticationRequiredError
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.cierra_lo_que_no_se_probo import avisa_de_apple
from src.modules.user.application.services.encola_la_revocacion import encola_la_revocacion
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId

__all__ = [
    "AppleNotLinkedError",
    "AppleOnlySignInMethodError",
    "ReauthenticationRequiredError",
    "UnlinkAppleAccountUseCase",
]


class AppleNotLinkedError(ValueError):
    """La cuenta no tiene Apple vinculado: APPLE_NOT_LINKED."""


class AppleOnlySignInMethodError(ValueError):
    """Apple es su única forma de entrar (ni contraseña ni otro proveedor):
    APPLE_ONLY_SIGN_IN_METHOD."""


class UnlinkAppleAccountUseCase:
    """Desvincula Apple de la cuenta con sesión y revoca su token."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        revocaciones: IntentaLasRevocaciones,
        *,
        email_service: IEmailService,
        security_audit: ISecurityAuditLogger,
    ):
        self._uow = uow
        self._revocaciones = revocaciones
        self._email_service = email_service
        self._security_audit = security_audit

    async def execute(
        self, request: UnlinkAppleAccountRequestDTO, *, reautenticado: bool = False
    ) -> UnlinkAppleAccountResponseDTO:
        """
        Raises:
            ReauthenticationRequiredError: Con contraseña y sin la marca (antes de mirar
                los vínculos: el 403 no dice si hay Apple vinculado)
            AppleNotLinkedError: No tiene Apple
            AppleOnlySignInMethodError: Sin contraseña ni otro proveedor
            ValueError: La cuenta no existe
        """
        uid = UserId(request.user_id)

        async with self._uow:
            # Primero la fila bloqueada: una toma o un restablecimiento a la vez no dejan
            # la cuenta sin forma de entrar
            user = await self._uow.users.find_by_id_for_update(uid)
            if user is None:
                raise ValueError("User not found")
            # Con contraseña, la marca, antes de mirar los vínculos: el 403 no dice si hay
            # Apple. Sin contraseña no hay qué confirmar (como al vincular)
            if user.has_password and not reautenticado:
                raise ReauthenticationRequiredError("Enter your current password first")
            vinculos = await self._uow.oauth_accounts.find_by_user_id(uid)
            apple = next((v for v in vinculos if v.provider == OAuthProvider.APPLE), None)
            if apple is None:
                raise AppleNotLinkedError("No Apple account linked to this user")
            otro_proveedor = any(v.provider != OAuthProvider.APPLE for v in vinculos)
            if not user.has_password and not otro_proveedor:
                raise AppleOnlySignInMethodError(
                    "Apple is your only sign-in method. Set a password first."
                )
            # Encolada con el vínculo: si la transacción se confirma, no se pierde
            encoladas = await encola_la_revocacion(self._uow, apple)
            await self._uow.oauth_accounts.delete(apple)
            await self._uow.users.save(user)

        registra_sin_romper(
            "Apple unlink",
            lambda: self._security_audit.log_oauth_account_unlinked(
                provider=OAuthProvider.APPLE,
                user_id=request.user_id,
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
            ),
        )
        await avisa_de_apple(self._email_service, user, linked=False)
        # Lo último: revocar al momento, en su propia sesión y sin cambiar la respuesta
        await self._revocaciones.intenta(encoladas)

        return UnlinkAppleAccountResponseDTO(
            message="Apple account unlinked successfully",
            provider=OAuthProvider.APPLE.value,
        )
