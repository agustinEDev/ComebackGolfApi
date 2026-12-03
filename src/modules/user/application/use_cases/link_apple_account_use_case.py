"""
Link Apple Account Use Case - Application Layer (ADR-060)

Vincular Apple a la cuenta con sesión, con las reglas de vincular Google: el correo de
la cuenta verificado, la contraseña recién confirmada si la tiene (la marca de
/auth/reauthenticate), un Apple por cuenta y un Apple en una sola cuenta. El refresh
token se guarda cifrado, para revocarlo al desvincular o borrar la cuenta.
"""

from src.modules.user.application.dto.apple_dto import LinkAppleAccountResponseDTO
from src.modules.user.application.exceptions import ReauthenticationRequiredError
from src.modules.user.application.ports.apple_sign_in_service_interface import (
    IAppleSignInService,
)
from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    ICifradoDeSecretos,
)
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.ports.sello_de_vuelta_port import ISelloDeVuelta
from src.modules.user.application.services.canje_de_apple import (
    AppleEmailMissingError,
    PeticionDeApple,
    canjea,
    codigo_de_la_peticion,
)
from src.modules.user.application.services.cierra_lo_que_no_se_probo import avisa_de_apple
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.errors.user_errors import (
    IdentidadYaVinculadaError,
    ProveedorYaVinculadoError,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId

__all__ = [
    "AppleAlreadyLinkedError",
    "AppleAlreadyLinkedToAnotherAccountError",
    "AppleEmailMissingError",
    "AppleLinkNeedsVerifiedEmailError",
    "LinkAppleAccountUseCase",
    "ReauthenticationRequiredError",
]


class AppleLinkNeedsVerifiedEmailError(ValueError):
    """Vincular Apple pide el correo de la cuenta verificado, como Google (#749):
    APPLE_LINK_NEEDS_VERIFIED_EMAIL."""


class AppleAlreadyLinkedError(ValueError):
    """La cuenta ya tiene un Apple (este u otro): APPLE_ALREADY_LINKED."""


class AppleAlreadyLinkedToAnotherAccountError(ValueError):
    """Ese Apple ya está vinculado a otra cuenta: APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT."""


class LinkAppleAccountUseCase:
    """Vincula Apple a la cuenta con sesión."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        apple: IAppleSignInService,
        sello: ISelloDeVuelta,
        cifrado: ICifradoDeSecretos,
        revocaciones: IntentaLasRevocaciones,
        *,
        security_audit: ISecurityAuditLogger,
        email_service: IEmailService,
    ):
        self._uow = uow
        # El token recién canjeado de un vínculo rechazado, revocado en su propia sesión
        self._revocaciones = revocaciones
        self._apple = apple
        self._sello = sello
        self._cifrado = cifrado
        self._security_audit = security_audit
        self._email_service = email_service

    async def execute(
        self, request: PeticionDeApple, user_id: str, *, reautenticado: bool = False
    ) -> LinkAppleAccountResponseDTO:
        """
        Raises:
            AppleLinkNeedsVerifiedEmailError: El correo de la cuenta sin verificar
            ReauthenticationRequiredError: Con contraseña y sin la marca
            AppleAuthFailedError: Ticket, código o id_token que no valen
            AppleEmailMissingError: Apple no dio correo
            AppleAlreadyLinkedError: La cuenta ya tiene un Apple
            AppleAlreadyLinkedToAnotherAccountError: Ese Apple es de otra cuenta
        """
        uid = UserId(user_id)
        # Antes de abrir el ticket y de gastar el código de Apple, como con Google
        async with self._uow:
            cuenta = await self._uow.users.find_by_id(uid)
        if cuenta is None or not cuenta.email_verified:
            raise AppleLinkNeedsVerifiedEmailError("Verify your email before linking Apple")
        if cuenta.has_password and not reautenticado:
            raise ReauthenticationRequiredError("Enter your current password first")

        codigo = codigo_de_la_peticion(request, self._sello)
        identidad = await canjea(self._apple, codigo, request.nonce)
        try:
            cuenta = await self._vincula(uid, identidad, reautenticado=reautenticado)
        except Exception:
            # Rechazado tras el canje: el token que dio Apple no se guarda. Se revoca lo
            # mejor posible, en su propia sesión, y el rechazo sale igual
            await self._revocaciones.revoca_el_token_fresco(identidad)
            raise
        email = identidad.email or ""

        registra_sin_romper(
            "Apple link",
            lambda: self._security_audit.log_oauth_account_linked(
                provider=OAuthProvider.APPLE,
                user_id=user_id,
                automatic=False,
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
            ),
        )
        await avisa_de_apple(self._email_service, cuenta, linked=True)

        return LinkAppleAccountResponseDTO(
            message="Apple account linked successfully",
            provider=OAuthProvider.APPLE.value,
            provider_email=email,
        )

    async def _vincula(
        self, uid: UserId, identidad: IdentidadExterna, *, reautenticado: bool
    ) -> User:
        """
        El vínculo, en una transacción con la fila bloqueada.

        Raises:
            AppleEmailMissingError, AppleLinkNeedsVerifiedEmailError,
            ReauthenticationRequiredError (se puso contraseña durante el canje),
            AppleAlreadyLinkedError, AppleAlreadyLinkedToAnotherAccountError (también
            si otra petición vincula a la vez: lo dice la restricción que salta)
        """
        if not identidad.email:
            # provider_email es obligatorio en el vínculo
            raise AppleEmailMissingError("Apple did not provide an email")
        token_cifrado = (
            self._cifrado.cifra(identidad.refresh_token, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE)
            if identidad.refresh_token and identidad.client_id
            else None
        )
        try:
            async with self._uow:
                # Otra vez, con la fila bloqueada: un cambio de correo a la vez
                cuenta = await self._uow.users.find_by_id_for_update(uid)
                if cuenta is None or not cuenta.email_verified:
                    raise AppleLinkNeedsVerifiedEmailError("Verify your email before linking Apple")
                # Y la contraseña, otra vez: un restablecimiento confirmado durante el canje
                # la pone, y entonces este vínculo también pide la marca
                if cuenta.has_password and not reautenticado:
                    raise ReauthenticationRequiredError("Enter your current password first")
                ya = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
                    OAuthProvider.APPLE, identidad.subject
                )
                if ya is not None and ya.user_id != uid:
                    raise AppleAlreadyLinkedToAnotherAccountError(
                        "This Apple account is already linked to another user"
                    )
                if ya is not None or await self._uow.oauth_accounts.find_by_user_id_and_provider(
                    uid, OAuthProvider.APPLE
                ):
                    raise AppleAlreadyLinkedError("You already have an Apple account linked")
                await self._uow.oauth_accounts.save(
                    UserOAuthAccount.create(
                        user_id=uid,
                        provider=OAuthProvider.APPLE,
                        provider_user_id=identidad.subject,
                        provider_email=identidad.email,
                        refresh_token_cifrado=token_cifrado,
                        client_id=identidad.client_id if token_cifrado else None,
                        is_private_email=identidad.is_private_email,
                    )
                )
        except IdentidadYaVinculadaError as error:
            # Otra petición vinculó este Apple a la vez (a esta u otra cuenta)
            raise AppleAlreadyLinkedToAnotherAccountError(
                "This Apple account was linked concurrently"
            ) from error
        except ProveedorYaVinculadoError as error:
            raise AppleAlreadyLinkedError("An Apple account was linked concurrently") from error
        return cuenta
