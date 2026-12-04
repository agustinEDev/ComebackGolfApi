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

from src.modules.user.application.dto.oauth_dto import (
    GoogleLoginRequestDTO,
    GoogleLoginResponseDTO,
)
from src.modules.user.application.dto.preferences_dto import idioma_de
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.ports.aviso_de_nuevo_inicio_port import IAvisoDeNuevoInicio
from src.modules.user.application.ports.cifrado_de_secretos_port import ICifradoDeSecretos
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.google_oauth_service_interface import (
    IGoogleOAuthService,
)
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.ports.token_service_interface import ITokenService
from src.modules.user.application.services.emite_la_sesion import (
    DatosDeLaPeticion,
    EmiteLaSesion,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.resuelve_la_cuenta_externa import (
    CorreoExternoSinVerificarError,
    CuentaYaVinculadaConOtraIdentidadError,
    ResuelveLaCuentaExterna,
)
from src.modules.user.application.use_cases.register_device_use_case import (
    RegisterDeviceUseCase,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)


class GoogleEmailNotVerifiedError(ValueError):
    """Google no ha verificado el correo de esa cuenta: ni alta ni vínculo.

    Sin esta regla, cualquiera con una cuenta de Google con tu dirección, sin
    verificar, entraba en la tuya (el vínculo automático por correo) o te la dejaba
    ocupada (el alta). La ruta responde 400 con GOOGLE_EMAIL_NOT_VERIFIED.
    """


class GoogleAccountLinkedToAnotherGoogleError(ValueError):
    """La cuenta de ese correo ya tiene vinculado OTRO Google (otro `sub`).

    Un Google por cuenta, y nunca se cambia en silencio (decidido el 2 dic 2026): el dueño
    entra con su correo y contraseña, quita el de antes desde el perfil y vincula el nuevo.
    La ruta responde 409 con GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE.
    """


class GoogleLoginUseCase:
    """
    Caso de uso para login/registro con Google OAuth.

    Flujo:
    1. Intercambiar authorization code por user info de Google
    2. Resolver la cuenta (ResuelveLaCuentaExterna): vínculo → login; correo
       verificado → auto-link (o la toma, si no estaba verificada); si no, alta
    3. Emitir la sesión (EmiteLaSesion)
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
        cifrado: ICifradoDeSecretos | None = None,
        revocaciones: IntentaLasRevocaciones | None = None,
    ):
        self._google_oauth_service = google_oauth_service
        # El cifrado es para los proveedores con refresh token (Apple, ADR-060); Google no
        # trae y funciona sin él (Apple apagado)
        # Y la revocación: tomar una cuenta sin verificar quita sus vínculos (un Apple
        # con su token, quizá), que se revocan al final (ADR-060)
        self._resuelve = ResuelveLaCuentaExterna(
            uow,
            security_audit=security_audit,
            email_service=email_service,
            cifrado=cifrado,
            revocaciones=revocaciones,
        )
        self._emite = EmiteLaSesion(
            uow,
            token_service,
            register_device_use_case,
            aviso_de_nuevo_inicio,
            security_audit=security_audit,
        )

    async def execute(self, request: GoogleLoginRequestDTO) -> GoogleLoginResponseDTO:
        """
        Ejecuta el flujo de login/registro con Google.

        Args:
            request: DTO con authorization_code y contexto HTTP

        Returns:
            GoogleLoginResponseDTO con tokens, usuario e is_new_user flag

        Raises:
            GoogleEmailNotVerifiedError: Sin vínculo y sin el correo verificado por Google
            GoogleAccountLinkedToAnotherGoogleError: La cuenta ya tiene otro Google
            AccountDeactivatedException: La cuenta está desactivada
            ValueError: Si el authorization code es inválido
        """
        google_info = await self._google_oauth_service.exchange_code_for_user_info(
            request.authorization_code,
            code_verifier=request.code_verifier,
            from_app=request.from_app,
        )
        identidad = google_info.como_identidad()

        try:
            cuenta = await self._resuelve.resuelve(
                identidad,
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
                language=idioma_de(request.language),
            )
        except CorreoExternoSinVerificarError as error:
            raise GoogleEmailNotVerifiedError("Google email is not verified") from error
        except CuentaYaVinculadaConOtraIdentidadError as error:
            raise GoogleAccountLinkedToAnotherGoogleError(
                "Account already linked to another Google account"
            ) from error

        sesion = await self._emite.emite(
            cuenta.user,
            identidad,
            DatosDeLaPeticion(
                ip_address=request.ip_address,
                user_agent=request.user_agent,
                device_id_from_cookie=request.device_id_from_cookie,
                installed_app=request.installed_app,
                country_code=request.country_code,
            ),
            es_alta=cuenta.es_nueva,
        )

        return GoogleLoginResponseDTO(
            access_token=sesion.access_token,
            refresh_token=sesion.refresh_token,
            csrf_token=sesion.csrf_token,
            user=UserResponseDTO.model_validate(cuenta.user),
            is_new_user=cuenta.es_nueva,
            device_id=sesion.device_id,
        )
