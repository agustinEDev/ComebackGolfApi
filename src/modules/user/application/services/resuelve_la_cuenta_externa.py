"""
De quién es la cuenta de una identidad externa (Google, y los que vengan).

Las mismas reglas para cualquier proveedor, en este orden:
1. Vínculo con ese proveedor y ese id → su cuenta
2. Sin vínculo, solo con el correo verificado por el proveedor:
   - una cuenta con ese correo → se vincula sola; si no estaba verificada, el proveedor
     se la queda sin lo que no se probó (contraseña, sesiones, otros vínculos; #749)
   - una cuenta verificada con ese correo ya vinculada a OTRO id de ese proveedor → un
     rechazo: un vínculo por proveedor, y nunca se cambia sin que lo pida su dueño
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
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.email import Email
from src.modules.user.domain.value_objects.language import Language
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_id import UserId


class CorreoExternoSinVerificarError(ValueError):
    """El proveedor no ha verificado el correo: ni alta ni vínculo por él.

    Sin esta regla, cualquiera con una cuenta del proveedor con tu dirección, sin
    verificar, entraba en la tuya (el vínculo automático por correo) o te la dejaba
    ocupada (el alta). Cada caso de uso lo traduce a su error (p. ej. el de Google).
    """


class CorreoExternoAusenteError(ValueError):
    """El proveedor no da correo y no hay vínculo: ni alta ni vínculo sin él (p. ej.
    APPLE_EMAIL_MISSING). Con el vínculo ya hecho, el `sub` basta."""


class CuentaYaVinculadaConOtraIdentidadError(ValueError):
    """La cuenta de ese correo ya tiene vinculado OTRO id de ese proveedor.

    Un vínculo por proveedor (`uq_user_provider`): sin esta regla, el vínculo automático
    chocaba con la restricción y daba un 500 (p. ej. un administrador de Google Workspace
    que vuelve a crear al usuario: un `sub` nuevo con el mismo correo verificado). Nunca
    se sustituye en silencio: el dueño entra con su contraseña, quita el de antes desde el
    perfil y vincula el nuevo. Cada caso de uso lo traduce a su error (p. ej. el de Google).

    Attributes:
        provider: El proveedor
        user_id: La cuenta, para el log (nunca para la respuesta)
    """

    def __init__(self, provider: OAuthProvider, user_id: UserId):
        super().__init__(f"Account already linked to another {provider.value} identity")
        self.provider = provider
        self.user_id = user_id


class IdentidadVinculadaAOtraCuentaError(ValueError):
    """Ese id del proveedor se vinculó a OTRA cuenta a la vez (otra petición).

    Un ValueError, como antes: la ruta lo sigue tratando como un fallo del acceso.

    Attributes:
        user_id: La cuenta de ese correo, para el log (nunca para la respuesta)
    """

    def __init__(self, mensaje: str, user_id: UserId):
        super().__init__(mensaje)
        self.user_id = user_id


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
        revocaciones: IntentaLasRevocaciones | None = None,
    ):
        """
        Args:
            cifrado: Para guardar el refresh token del proveedor (Apple). Opcional: sin él
                (Apple apagado) solo se resuelven identidades sin token
            revocaciones: Revoca, como último paso de una toma y en su propia sesión, los
                tokens de Apple de los vínculos que se le quitaron (ADR-060)
        """
        self._revocaciones = revocaciones
        self._uow = uow
        self._security_audit = security_audit
        self._email_service = email_service
        self._cifrado = cifrado

    async def resuelve(
        self,
        identidad: IdentidadExterna,
        *,
        ip_address: str,
        user_agent: str,
        language: Language | None = None,
    ) -> CuentaResuelta:
        """
        La cuenta de esa identidad, en una transacción; tras ella, sus avisos y su log.
        `language`, el de la web: lo guarda una cuenta que se crea ahora, o una sin
        verificar que el proveedor se queda (ADR-064).

        Raises:
            CorreoExternoAusenteError: Sin vínculo y sin correo
            CorreoExternoSinVerificarError: Sin vínculo y sin el correo verificado
            CuentaYaVinculadaConOtraIdentidadError: La cuenta verificada de ese correo ya
                tiene otro id de ese proveedor
            IdentidadVinculadaAOtraCuentaError: Ese id se vinculó a otra cuenta a la vez
            ValueError: La cuenta cambió durante el acceso
            RuntimeError: Trae refresh token y no hay cifrado configurado (nada escrito)
        Los tres rechazos (correo sin verificar, otro id, vinculado a otra) van al log.
        """
        token_cifrado = self._cifra_el_token(identidad)
        proveedor = identidad.provider.value
        try:
            cuenta = await self._en_la_transaccion(identidad, token_cifrado, language)
        except CuentaYaVinculadaConOtraIdentidadError as error:
            motivo = f"{proveedor} account linked to another {proveedor} identity"
            self._apunta_el_rechazo(identidad, error.user_id, motivo, ip_address, user_agent)
            raise
        except IdentidadVinculadaAOtraCuentaError as error:
            motivo = f"{proveedor} identity linked to another account"
            self._apunta_el_rechazo(identidad, error.user_id, motivo, ip_address, user_agent)
            raise
        except CorreoExternoSinVerificarError:
            # Sin cuenta: no se llegó a buscar ninguna
            motivo = f"{proveedor} email not verified"
            self._apunta_el_rechazo(identidad, None, motivo, ip_address, user_agent)
            raise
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
        self, identidad: IdentidadExterna, token_cifrado: str | None, language: Language | None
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
                await self._guarda_el_token(oauth_account, identidad, token_cifrado, user)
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
                    # Un login: también guarda el token de este acceso
                    await self._guarda_el_token(ya, identidad, token_cifrado, user)
                    return CuentaResuelta(user, False, False, None)
                if ya is not None:
                    # Vinculada a otra cuenta a la vez: un rechazo, no un duplicado
                    raise IdentidadVinculadaAOtraCuentaError(
                        f"{nombre} account already linked to another user", user.id
                    )
                # Desactivada: sin vincular ni verificar el correo. Un login rechazado no
                # cambia la cuenta (/code-review); quien emite la sesión da el 403
                if not user.is_active:
                    return CuentaResuelta(user, False, False, None)
                # Verificada y con otro id de este proveedor: un rechazo, antes de escribir
                # nada. Sin verificar no hace falta: la toma quita todos sus vínculos
                if (
                    user.email_verified
                    and await self._uow.oauth_accounts.find_by_user_id_and_provider(
                        user.id, identidad.provider
                    )
                ):
                    raise CuentaYaVinculadaConOtraIdentidadError(identidad.provider, user.id)
                cerrado = await self._vincula(user, identidad, token_cifrado, language)
                return CuentaResuelta(user, False, True, cerrado)

            return CuentaResuelta(
                await self._da_de_alta(identidad, token_cifrado, language), True, False, None
            )

    async def _guarda_el_token(
        self,
        vinculo: UserOAuthAccount,
        identidad: IdentidadExterna,
        token_cifrado: str | None,
        user: User,
    ) -> None:
        """
        En un login con el vínculo ya hecho, el token de este acceso se guarda (el último
        de su cliente, ADR-060). Sin token, lo guardado no cambia.

        Antes de leer los tokens se bloquea la cuenta y luego el vínculo (el orden de
        ADR-059), y se relee el vínculo: otro acceso a la vez espera y ve lo que este
        confirma, y ninguno pisa el token del otro cliente. Con la cuenta desactivada el
        acceso se rechaza después: el token de un cliente que ya tiene uno no se cambia
        (revisor L2), pero el de un cliente sin ninguno sí se guarda, para revocarlo al
        borrar la cuenta (nadie más lo revocaría: el Apple está vinculado).
        """
        if token_cifrado is None or identidad.client_id is None:
            return
        bloqueada = await self._uow.users.find_by_id_for_update(user.id)
        actual = await self._uow.oauth_accounts.find_by_id_for_update(vinculo.id)
        if bloqueada is None or actual is None:
            return
        if not bloqueada.is_active and actual.tiene_token_de(identidad.client_id):
            return
        actual.actualiza_el_token(token_cifrado, identidad.client_id)
        await self._uow.oauth_accounts.save(actual)

    async def _vincula(
        self,
        user: User,
        identidad: IdentidadExterna,
        token_cifrado: str | None,
        language: Language | None,
    ) -> LoCerrado | None:
        """
        Vincula la identidad a la cuenta de su correo, dentro de la transacción.

        Una cuenta SIN verificar la pudo crear cualquiera con este correo: el proveedor,
        que lo verificó, se la queda; sin la contraseña que nunca se demostró, sin sus
        sesiones de antes ni los vínculos que dejó quien la creó (pre-captura, #749), y
        con el idioma de este acceso en vez de las preferencias de quien la creó (ADR-064).
        """
        cerrado = None
        if user.claim_with_verified_oauth(language=language):
            cerrado = await cierra_lo_que_no_se_probo(
                self._uow, user.id, salvo=(identidad.provider, identidad.subject)
            )
        await self._uow.oauth_accounts.save(self._vinculo(user, identidad, token_cifrado))
        await self._uow.users.save(user)
        return cerrado

    async def _da_de_alta(
        self, identidad: IdentidadExterna, token_cifrado: str | None, language: Language | None
    ) -> User:
        """Una cuenta nueva con los datos del proveedor (y el idioma de la web), dentro de
        la transacción."""
        user = User.create_from_oauth(
            first_name=identidad.first_name,
            last_name=identidad.last_name,
            email_str=self._correo(identidad),
            email_verified=identidad.email_verified,
            language=language,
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

    def _apunta_el_rechazo(
        self,
        identidad: IdentidadExterna,
        user_id: UserId | None,
        motivo: str,
        ip_address: str,
        user_agent: str,
    ) -> None:
        """Un acceso rechazado al log de seguridad, con su motivo (el correo, enmascarado
        por el log). El log nunca cambia la respuesta."""
        registra_sin_romper(
            f"{identidad.nombre_del_proveedor} login",
            lambda: self._security_audit.log_login_attempt(
                user_id=str(user_id.value) if user_id is not None else None,
                # Sin correo del proveedor (Apple puede no darlo): vacío, el log lo enmascara
                email=identidad.email or "",
                success=False,
                failure_reason=motivo,
                ip_address=ip_address,
                user_agent=user_agent,
            ),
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
        if cerrado is not None and self._revocaciones is not None:
            # Lo último de una toma: los tokens de Apple de los vínculos quitados, en su
            # propia sesión y sin cambiar la respuesta
            await self._revocaciones.intenta(cerrado.revocaciones)
