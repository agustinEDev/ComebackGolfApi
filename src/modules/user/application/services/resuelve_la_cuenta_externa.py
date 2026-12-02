"""
De quién es la cuenta de una identidad externa (Google, y los que vengan).

Las mismas reglas para cualquier proveedor, en este orden:
1. Vínculo con ese proveedor y ese id → su cuenta
2. Sin vínculo, solo con el correo verificado por el proveedor:
   - una cuenta con ese correo → se vincula sola; si no estaba verificada, el proveedor
     se la queda sin lo que no se probó (contraseña, sesiones, otros vínculos; #749)
   - ninguna → una cuenta nueva
Tras la transacción, los avisos y el log de la toma y del vínculo automático.

Si el proveedor da un refresh token (Apple, ADR-060), el vínculo lo guarda cifrado con
su client id (al crearlo y en cada login, el último). Sin cifrado configurado, una
identidad con token falla antes de escribir nada. El correo solo hace falta sin vínculo:
con el `sub` ya vinculado se entra aunque el proveedor no lo mande.
"""

from dataclasses import dataclass

from src.modules.user.application.ports.cifrado_de_secretos_port import (
    CONTEXTO_REFRESH_TOKEN_DE_APPLE,
    ICifradoDeSecretos,
)
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.services.cierra_lo_que_no_se_probo import (
    LoCerrado,
    avisa_de_la_toma,
    avisa_del_vinculo,
    cierra_lo_que_no_se_probo,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.email import Email


class CorreoExternoSinVerificarError(ValueError):
    """El proveedor no ha verificado el correo: ni alta ni vínculo por él.

    Sin esta regla, cualquiera con una cuenta del proveedor con tu dirección, sin
    verificar, entraba en la tuya (el vínculo automático por correo) o te la dejaba
    ocupada (el alta). Cada caso de uso lo traduce a su error (p. ej. el de Google).
    """


class CorreoExternoAusenteError(ValueError):
    """El proveedor no da correo y no hay vínculo: ni alta ni vínculo sin él (p. ej.
    APPLE_EMAIL_MISSING). Con el vínculo ya hecho, el `sub` basta."""


@dataclass(frozen=True)
class CuentaResuelta:
    """La cuenta, y qué pasó al resolverla.

    Attributes:
        user: La cuenta
        es_nueva: Se ha creado ahora
        vinculada: Se ha vinculado ahora, por el correo
        cerrado: Lo que se cerró si se quedó una cuenta sin verificar; si no, None
    """

    user: User
    es_nueva: bool
    vinculada: bool
    cerrado: LoCerrado | None


class ResuelveLaCuentaExterna:
    """Resuelve (y si hace falta vincula o crea) la cuenta de una identidad externa."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        *,
        security_audit: ISecurityAuditLogger,
        email_service: IEmailService,
        cifrado: ICifradoDeSecretos | None = None,
    ):
        """
        Args:
            cifrado: Para guardar el refresh token del proveedor (Apple). Opcional: sin él
                (Apple apagado) solo se resuelven identidades sin token
        """
        self._uow = uow
        self._security_audit = security_audit
        self._email_service = email_service
        self._cifrado = cifrado

    async def resuelve(
        self, identidad: IdentidadExterna, *, ip_address: str, user_agent: str
    ) -> CuentaResuelta:
        """
        La cuenta de esa identidad, en una transacción; tras ella, sus avisos y su log.

        Raises:
            CorreoExternoAusenteError: Sin vínculo y sin correo
            CorreoExternoSinVerificarError: Sin vínculo y sin el correo verificado
            ValueError: La cuenta cambió o ese id está vinculado a otra a la vez
            RuntimeError: Trae refresh token y no hay cifrado configurado (nada escrito)
        """
        token_cifrado = self._cifra_el_token(identidad)
        cuenta = await self._en_la_transaccion(identidad, token_cifrado)
        await self._tras_la_transaccion(identidad, cuenta, ip_address, user_agent)
        return cuenta

    def _cifra_el_token(self, identidad: IdentidadExterna) -> str | None:
        """El refresh token, cifrado; None si no trae. Sin cifrado, falla cerrado."""
        if not identidad.refresh_token:
            return None
        if self._cifrado is None:
            raise RuntimeError(f"{identidad.nombre_del_proveedor} refresh token without a cipher")
        if not identidad.client_id:
            # Sin él no se podría revocar nunca
            raise ValueError(f"{identidad.nombre_del_proveedor} refresh token without a client id")
        return self._cifrado.cifra(
            identidad.refresh_token, contexto=CONTEXTO_REFRESH_TOKEN_DE_APPLE
        )

    async def _en_la_transaccion(
        self, identidad: IdentidadExterna, token_cifrado: str | None
    ) -> CuentaResuelta:
        """Todas las lecturas y escrituras en una sola transacción UoW."""
        nombre = identidad.nombre_del_proveedor
        async with self._uow:
            oauth_account = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
                identidad.provider, identidad.subject
            )

            if oauth_account:
                user = await self._uow.users.find_by_id(oauth_account.user_id)
                if not user:
                    raise ValueError("User associated with OAuth account not found")
                if token_cifrado is not None and identidad.client_id is not None:
                    # El último token es el que hay que revocar (ADR-060)
                    oauth_account.actualiza_el_token(token_cifrado, identidad.client_id)
                    await self._uow.oauth_accounts.save(oauth_account)
                return CuentaResuelta(user, False, False, None)

            # Sin vínculo: un alta o un vínculo por correo, y sin correo no hay ninguno
            if not identidad.email:
                raise CorreoExternoAusenteError(f"{nombre} did not provide an email")

            # Sin cuenta vinculada: un alta o un vínculo por correo. Solo con el correo
            # verificado por el proveedor: si no, la dirección no es necesariamente suya
            if not identidad.email_verified:
                raise CorreoExternoSinVerificarError(f"{nombre} email is not verified")

            email = Email(identidad.email)
            user = await self._uow.users.find_by_email(email)

            if user:
                # Con la fila bloqueada, también si está verificada: un login con
                # contraseña a la vez espera y ve el cambio, y se ve si la desactivaron
                # o le cambiaron el correo justo antes (revisor de #749, tabla)
                bloqueada = await self._uow.users.find_by_id_for_update(user.id)
                if bloqueada is None:
                    raise ValueError("User not found")
                # Y que siga siendo la cuenta de ESE correo: si lo cambió justo antes,
                # el proveedor no tiene nada que demostrar sobre ella
                if bloqueada.email != email:
                    raise ValueError(f"Account changed during {nombre} sign-in")
                user = bloqueada
                # Otra petición a la vez (otra pestaña) pudo vincular ya esta identidad:
                # entonces es un login con ella, sin vincular de nuevo
                ya = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
                    identidad.provider, identidad.subject
                )
                if ya is not None and ya.user_id == user.id:
                    return CuentaResuelta(user, False, False, None)
                if ya is not None:
                    # Vinculada a otra cuenta a la vez: un rechazo, no un duplicado
                    raise ValueError(f"{nombre} account already linked to another user")
                # Desactivada: sin vincular ni verificar el correo. Un login rechazado no
                # cambia la cuenta (/code-review); quien emite la sesión da el 403
                if not user.is_active:
                    return CuentaResuelta(user, False, False, None)
                cerrado = await self._vincula(user, identidad, token_cifrado)
                return CuentaResuelta(user, False, True, cerrado)

            return CuentaResuelta(
                await self._da_de_alta(identidad, token_cifrado), True, False, None
            )

    async def _vincula(
        self, user: User, identidad: IdentidadExterna, token_cifrado: str | None
    ) -> LoCerrado | None:
        """
        Vincula la identidad a la cuenta de su correo, dentro de la transacción.

        Una cuenta SIN verificar la pudo crear cualquiera con este correo: el proveedor,
        que lo verificó, se la queda; sin la contraseña que nunca se demostró, sin sus
        sesiones de antes ni los vínculos que dejó quien la creó (pre-captura, #749).
        """
        cerrado = None
        if user.claim_with_verified_oauth():
            cerrado = await cierra_lo_que_no_se_probo(
                self._uow, user.id, salvo=(identidad.provider, identidad.subject)
            )
        await self._uow.oauth_accounts.save(self._vinculo(user, identidad, token_cifrado))
        await self._uow.users.save(user)
        return cerrado

    async def _da_de_alta(self, identidad: IdentidadExterna, token_cifrado: str | None) -> User:
        """Una cuenta nueva con los datos del proveedor, dentro de la transacción."""
        user = User.create_from_oauth(
            first_name=identidad.first_name,
            last_name=identidad.last_name,
            email_str=self._correo(identidad),
            email_verified=identidad.email_verified,
        )
        vinculo = self._vinculo(user, identidad, token_cifrado)
        await self._uow.users.save(user)
        await self._uow.oauth_accounts.save(vinculo)
        return user

    @staticmethod
    def _correo(identidad: IdentidadExterna) -> str:
        """El correo, que sin vínculo ya se comprobó que está."""
        if not identidad.email:
            raise CorreoExternoAusenteError(
                f"{identidad.nombre_del_proveedor} did not provide an email"
            )
        return identidad.email

    @classmethod
    def _vinculo(
        cls, user: User, identidad: IdentidadExterna, token_cifrado: str | None
    ) -> UserOAuthAccount:
        """El vínculo de la cuenta con esa identidad (con su token cifrado, si trae)."""
        return UserOAuthAccount.create(
            user_id=user.id,
            provider=identidad.provider,
            provider_user_id=identidad.subject,
            provider_email=cls._correo(identidad),
            refresh_token_cifrado=token_cifrado,
            client_id=identidad.client_id if token_cifrado else None,
            is_private_email=identidad.is_private_email,
        )

    async def _tras_la_transaccion(
        self,
        identidad: IdentidadExterna,
        cuenta: CuentaResuelta,
        ip_address: str,
        user_agent: str,
    ) -> None:
        """La toma y el vínculo automático, al log y por correo, ya guardados."""
        user, cerrado = cuenta.user, cuenta.cerrado
        audit = self._security_audit
        if cerrado is not None:
            # La toma de una cuenta sin verificar, al log, sin cambiar la respuesta
            registra_sin_romper(
                "Account claim",
                lambda: audit.log_unverified_account_claimed(
                    user_id=str(user.id.value),
                    devices_revoked=cerrado.dispositivos,
                    tokens_revoked=cerrado.tokens,
                    links_removed=cerrado.vinculos_quitados,
                    via=identidad.provider.value,
                    ip_address=ip_address,
                    user_agent=user_agent,
                ),
            )
            await avisa_de_la_toma(self._email_service, user, identidad.provider.value)
        elif cuenta.vinculada:
            # Una cuenta del proveedor con ese correo no siempre es el dueño del buzón:
            # que se entere (BE #753). En una toma ya va el aviso de cuenta asegurada
            await avisa_del_vinculo(self._email_service, user, identidad.provider, linked=True)
        if cuenta.vinculada:
            # Que quede rastro: un vínculo automático, por el correo, da acceso a la
            # cuenta. El log nunca cambia la respuesta
            registra_sin_romper(
                f"{identidad.nombre_del_proveedor} link",
                lambda: audit.log_oauth_account_linked(
                    provider=identidad.provider,
                    user_id=str(user.id.value),
                    automatic=True,
                    ip_address=ip_address,
                    user_agent=user_agent,
                ),
            )
