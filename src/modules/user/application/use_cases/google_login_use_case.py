"""
Google Login Use Case - Application Layer

Caso de uso para login/registro con Google OAuth.
Soporta tres flujos:
1. Usuario OAuth existente → login directo
2. Usuario email existente → auto-link + login; si su correo no estaba verificado,
   Google se la queda sin lo que no se probó (contraseña, sesiones, otro Google; #749)
3. Usuario nuevo → auto-register + login
Los flujos 2 y 3, solo con el correo verificado por Google.
"""

import logging

from src.modules.user.application.dto.device_dto import (
    UNRESOLVED_IP_PLACEHOLDER,
    AvisoDeNuevoInicioRequestDTO,
    RegisterDeviceRequestDTO,
    agente_para_el_registro,
)
from src.modules.user.application.dto.oauth_dto import (
    GoogleLoginRequestDTO,
    GoogleLoginResponseDTO,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.ports.aviso_de_nuevo_inicio_port import IAvisoDeNuevoInicio
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.google_oauth_service_interface import (
    GoogleUserInfo,
    IGoogleOAuthService,
)
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.ports.token_service_interface import ITokenService
from src.modules.user.application.services.cierra_lo_que_no_se_probo import (
    avisa_de_google,
    avisa_de_la_toma,
    cierra_lo_que_no_se_probo,
)
from src.modules.user.application.services.datos_del_acceso import datos_del_acceso
from src.modules.user.application.services.guarda_la_sesion import (
    CUENTA_DESACTIVADA,
    activa,
    guarda_la_sesion,
)
from src.modules.user.application.services.registra_sin_romper import registra_sin_romper
from src.modules.user.application.use_cases.register_device_use_case import (
    RegisterDeviceUseCase,
)
from src.modules.user.domain.entities.refresh_token import RefreshToken
from src.modules.user.domain.entities.user import User
from src.modules.user.domain.entities.user_oauth_account import UserOAuthAccount
from src.modules.user.domain.exceptions import AccountDeactivatedException
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.domain.value_objects.email import Email
from src.modules.user.domain.value_objects.oauth_provider import OAuthProvider
from src.modules.user.domain.value_objects.user_device_id import UserDeviceId

logger = logging.getLogger(__name__)


class GoogleEmailNotVerifiedError(ValueError):
    """Google no ha verificado el correo de esa cuenta: ni alta ni vínculo.

    Sin esta regla, cualquiera con una cuenta de Google con tu dirección, sin
    verificar, entraba en la tuya (el vínculo automático por correo) o te la dejaba
    ocupada (el alta). La ruta responde 400 con GOOGLE_EMAIL_NOT_VERIFIED.
    """


class GoogleLoginUseCase:
    """
    Caso de uso para login/registro con Google OAuth.

    Flujo:
    1. Intercambiar authorization code por user info de Google
    2. Buscar OAuth account existente → login directo
    3. Buscar usuario por email → auto-link + login (o la toma, si no estaba verificada)
    4. Crear usuario nuevo → auto-register + login
    """

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        token_service: ITokenService,
        google_oauth_service: IGoogleOAuthService,
        register_device_use_case: RegisterDeviceUseCase,
        aviso_de_nuevo_inicio: IAvisoDeNuevoInicio,
        *,
        security_audit: ISecurityAuditLogger,
        email_service: IEmailService,
    ):
        # El correo de «nuevo inicio de sesión» (BE #737)
        self._security_audit = security_audit
        # El aviso de cuenta asegurada (BE #753)
        self._email_service = email_service
        self._aviso_de_nuevo_inicio = aviso_de_nuevo_inicio
        self._uow = uow
        self._token_service = token_service
        self._google_oauth_service = google_oauth_service
        self._register_device_use_case = register_device_use_case

    async def _resolve_user(
        self, google_info: GoogleUserInfo
    ) -> tuple[User, bool, bool, tuple[int, int, int] | None]:
        """
        Resuelve el usuario para el login de Google.
        Todas las lecturas y escrituras se ejecutan dentro de una sola transacción UoW.

        Returns:
            Tuple of (user, is_new_user, linked, revocados): linked, si se vinculó por
            el correo; revocados, lo que se cerró si se quedó una cuenta sin verificar
        """
        async with self._uow:
            # Buscar OAuth account existente
            oauth_account = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
                OAuthProvider.GOOGLE, google_info.google_user_id
            )

            if oauth_account:
                user = await self._uow.users.find_by_id(oauth_account.user_id)
                if not user:
                    raise ValueError("User associated with OAuth account not found")
                return user, False, False, None

            # Sin cuenta vinculada: un alta o un vínculo por correo. Solo con el correo
            # verificado por Google: si no, la dirección no es necesariamente suya
            if not google_info.email_verified:
                raise GoogleEmailNotVerifiedError("Google email is not verified")

            # Buscar usuario por email
            email = Email(google_info.email)
            user = await self._uow.users.find_by_email(email)

            if user:
                # Con la fila bloqueada, también si está verificada: un login con
                # contraseña a la vez espera y ve el cambio, y se ve si la desactivaron
                # o le cambiaron el correo justo antes (revisor de #749, tabla)
                bloqueada = await self._uow.users.find_by_id_for_update(user.id)
                if bloqueada is None:
                    raise ValueError("User not found")
                # Y que siga siendo la cuenta de ESE correo: si lo cambió justo antes,
                # Google no tiene nada que demostrar sobre ella
                if bloqueada.email != email:
                    raise ValueError("Account changed during Google sign-in")
                user = bloqueada
                # Otra petición a la vez (otra pestaña) pudo vincular ya este Google:
                # entonces es un login con él, sin vincular de nuevo
                ya = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
                    OAuthProvider.GOOGLE, google_info.google_user_id
                )
                if ya is not None and ya.user_id == user.id:
                    return user, False, False, None
                if ya is not None:
                    # Vinculado a otra cuenta a la vez: un rechazo, no un duplicado
                    raise ValueError("Google account already linked to another user")
                # Desactivada: sin vincular Google ni verificar el correo. Un login
                # rechazado no cambia la cuenta (/code-review); execute da el 403
                if not user.is_active:
                    return user, False, False, None
                user, revocados = await self._auto_link_existing_user(user, google_info)
                return user, False, True, revocados

            return await self._auto_register_new_user(google_info), True, False, None

    async def _auto_link_existing_user(
        self, user: User, google_info: GoogleUserInfo
    ) -> tuple[User, tuple[int, int, int] | None]:
        """
        Auto-link Google account to existing user found by email.
        Ejecuta dentro del contexto UoW del caller (sin abrir transacción propia).

        Una cuenta SIN verificar la pudo crear cualquiera con este correo: Google,
        que lo verificó, se la queda; sin la contraseña que nunca se demostró y sin
        sus sesiones de antes (pre-captura, CodeRabbit en #749).

        Returns:
            (user, revocados): revocados, (dispositivos, tokens, googles quitados) si
            se la quedó
        """
        revocados = None
        if user.claim_with_verified_oauth():
            revocados = await cierra_lo_que_no_se_probo(self._uow, user.id)
        new_oauth = UserOAuthAccount.create(
            user_id=user.id,
            provider=OAuthProvider.GOOGLE,
            provider_user_id=google_info.google_user_id,
            provider_email=google_info.email,
        )
        await self._uow.oauth_accounts.save(new_oauth)

        await self._uow.users.save(user)
        return user, revocados

    async def _auto_register_new_user(self, google_info: GoogleUserInfo) -> User:
        """
        Auto-register a new user from Google profile.
        Ejecuta dentro del contexto UoW del caller (sin abrir transacción propia).
        """
        user = User.create_from_oauth(
            first_name=google_info.first_name,
            last_name=google_info.last_name,
            email_str=google_info.email,
            email_verified=google_info.email_verified,
        )
        new_oauth = UserOAuthAccount.create(
            user_id=user.id,
            provider=OAuthProvider.GOOGLE,
            provider_user_id=google_info.google_user_id,
            provider_email=google_info.email,
        )
        await self._uow.users.save(user)
        await self._uow.oauth_accounts.save(new_oauth)
        return user

    async def _register_device(
        self, request: GoogleLoginRequestDTO, user_id_str: str
    ) -> tuple[UserDeviceId, str, bool, bool]:
        """Register device: (device_id, device_id_str, avisa, lo dio de alta este login)."""
        # Siempre con dispositivo, también sin User-Agent (auditoría OWASP, A07)
        device_request = RegisterDeviceRequestDTO(
            user_id=user_id_str,
            user_agent=agente_para_el_registro(request.user_agent),
            ip_address=request.ip_address or UNRESOLVED_IP_PLACEHOLDER,
            device_id_from_cookie=request.device_id_from_cookie,
            installed_app=request.installed_app,
            country_code=request.country_code,
        )
        device_response = await self._register_device_use_case.execute(device_request)
        return (
            UserDeviceId.from_string(device_response.device_id),
            device_response.device_id,
            # Sin su cookie (nuevo, o solo por la huella) avisa (BE #737)
            device_response.is_new_device or not device_response.recognized_by_cookie,
            device_response.is_new_device,
        )

    async def execute(self, request: GoogleLoginRequestDTO) -> GoogleLoginResponseDTO:
        """
        Ejecuta el flujo de login/registro con Google.

        Args:
            request: DTO con authorization_code y contexto HTTP

        Returns:
            GoogleLoginResponseDTO con tokens, usuario e is_new_user flag

        Raises:
            ValueError: Si el authorization code es inválido
        """
        security_logger = self._security_audit
        ip_address = request.ip_address or "unknown"
        user_agent = request.user_agent or "unknown"

        # 1. Intercambiar code por info de Google
        google_info = await self._google_oauth_service.exchange_code_for_user_info(
            request.authorization_code,
            code_verifier=request.code_verifier,
            from_app=request.from_app,
        )

        # 2. Resolve user (existing OAuth, auto-link, or auto-register) — atomic
        user, is_new_user, vinculada, revocados = await self._resolve_user(google_info)
        if revocados is not None:
            # La toma de una cuenta sin verificar, al log, ya guardada y sin cambiar
            # la respuesta
            registra_sin_romper(
                "Account claim",
                lambda: security_logger.log_unverified_account_claimed(
                    user_id=str(user.id.value),
                    devices_revoked=revocados[0],
                    tokens_revoked=revocados[1],
                    google_unlinked=revocados[2],
                    ip_address=ip_address,
                    user_agent=user_agent,
                ),
            )
        if revocados is not None:
            await avisa_de_la_toma(self._email_service, user, "google")
        elif vinculada:
            # Un Google con ese correo no siempre es el dueño del buzón: que se entere
            # (BE #753, Agustín). En una toma ya va el aviso de cuenta asegurada
            await avisa_de_google(self._email_service, user, linked=True)
        if vinculada:
            # Que quede rastro, ya guardado y con la red: un Google vinculado solo, por
            # el correo, da acceso a la cuenta. El log nunca cambia la respuesta
            registra_sin_romper(
                "Google link",
                lambda: security_logger.log_google_account_linked(
                    user_id=str(user.id.value),
                    automatic=True,
                    ip_address=ip_address,
                    user_agent=user_agent,
                ),
            )

        # Una cuenta desactivada no entra (BE #744, auditoría OWASP): ni sesión, ni
        # dispositivo, ni correo de «nuevo inicio», como con la contraseña
        if not user.is_active:
            registra_sin_romper(
                "Google login",
                lambda: security_logger.log_login_attempt(
                    user_id=str(user.id.value),
                    email=google_info.email,
                    success=False,
                    failure_reason="Account deactivated by admin",
                    ip_address=ip_address,
                    user_agent=user_agent,
                ),
            )
            raise AccountDeactivatedException()

        # 3. Sin mirar el bloqueo por fallos de contraseña (BE #732): Google ya
        # demuestra que es él, y una cuenta solo de Google no tiene contraseña buena
        # con la que defenderse. Tampoco pone el respaldo a cero: suma todas las
        # redes y se acaba con su hora

        # 4. Login flow
        device_id, device_id_str, es_nuevo, dado_de_alta = await self._register_device(
            request, str(user.id.value)
        )

        # Después del dispositivo: el token de acceso lleva su id (BE #737)
        access_token = self._token_service.create_access_token(
            data=datos_del_acceso(str(user.id.value), device_id_str)
        )
        refresh_token_jwt = self._token_service.create_refresh_token(
            data={"sub": str(user.id.value)}
        )

        refresh_token_entity = RefreshToken.create(
            user_id=user.id, token=refresh_token_jwt, device_id=device_id, expires_in_days=7
        )

        # Con la fila bloqueada y la cuenta como al resolverla: activa y con ESTE Google
        # (a la vez, una toma pudo quitárselo; #749, tabla de caminos)
        async def comprueba(actual: User | None) -> str | None:
            """Activa y con ESTE Google vinculado a esta cuenta; si no, el motivo."""
            motivo = await activa(actual)
            if motivo is not None:
                return motivo
            vinculo = await self._uow.oauth_accounts.find_by_provider_and_provider_user_id(
                OAuthProvider.GOOGLE, google_info.google_user_id
            )
            if vinculo is None or vinculo.user_id != user.id:
                return "Google unlinked during sign-in"
            return None

        async def guarda() -> None:
            # Con la fila bloqueada: entró con su Google, así que el cupo diario de
            # correos de restablecer vuelve a cero (fase 3, M-2)
            user.reinicia_el_cupo_de_reset()
            await self._uow.users.save(user)
            await self._uow.refresh_tokens.save(refresh_token_entity)

        motivo = await guarda_la_sesion(
            self._uow, user.id, comprueba, guarda, device_id if dado_de_alta else None
        )
        if motivo is not None:
            registra_sin_romper(
                "Google login",
                lambda: security_logger.log_login_attempt(
                    user_id=str(user.id.value),
                    email=google_info.email,
                    success=False,
                    failure_reason=motivo,
                    ip_address=ip_address,
                    user_agent=user_agent,
                ),
            )
            if motivo == CUENTA_DESACTIVADA:
                raise AccountDeactivatedException()
            raise ValueError(motivo)

        # Si entra desde un dispositivo nuevo, se le avisa por correo (BE #737)
        # El alta con Google no avisa: es crear la cuenta
        # Al correo de la CUENTA, no al de Google: si la cuenta se vinculó con
        # otra dirección, o lo comprometido es la cuenta de Google, el aviso tiene
        # que llegar a su dueño (auditoría OWASP, 5 nov 2026)
        await self._aviso_de_nuevo_inicio.avisa(
            AvisoDeNuevoInicioRequestDTO(
                user_id=str(user.id.value),
                email=user.email.value if user.email else google_info.email,
                nombre=user.first_name,
                device_id=device_id_str,
                desconocido=es_nuevo,
                verificado=user.is_email_verified(),
                es_alta=is_new_user,
            )
        )

        registra_sin_romper(
            "Google login",
            lambda: security_logger.log_login_attempt(
                user_id=str(user.id.value),
                email=google_info.email,
                success=True,
                failure_reason=None,
                ip_address=ip_address,
                user_agent=user_agent,
            ),
        )

        return GoogleLoginResponseDTO(
            access_token=access_token,
            refresh_token=refresh_token_jwt,
            csrf_token=self._token_service.create_csrf_token(str(user.id.value)),
            user=UserResponseDTO.model_validate(user),
            is_new_user=is_new_user,
            device_id=device_id_str,
        )
