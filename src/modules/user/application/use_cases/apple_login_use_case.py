"""
Apple Login Use Case - Application Layer (ADR-060)

Entrar o darse de alta con Apple, con las mismas reglas que Google:
1. Vínculo con ese `sub` → login
2. Sin vínculo, solo con el correo verificado por Apple: cuenta con ese correo →
   vínculo automático (o la toma, si no estaba verificada); si no, alta
El código llega en el ticket de la vuelta (web, PWA, Android) o desde la hoja nativa de
iOS. El nombre solo sirve para el alta; sin él, la respuesta lo dice (`name_missing`).
"""

from src.modules.user.application.dto.apple_dto import (
    AppleLoginResponseDTO,
    AppleNativeLoginRequestDTO,
    AppleTicketLoginRequestDTO,
)
from src.modules.user.application.dto.preferences_dto import idioma_de
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.ports.apple_sign_in_service_interface import (
    IAppleSignInService,
)
from src.modules.user.application.ports.aviso_de_nuevo_inicio_port import IAvisoDeNuevoInicio
from src.modules.user.application.ports.cifrado_de_secretos_port import ICifradoDeSecretos
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.identidad_externa import IdentidadExterna
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.ports.sello_de_vuelta_port import ISelloDeVuelta
from src.modules.user.application.ports.token_service_interface import ITokenService
from src.modules.user.application.services.canje_de_apple import (
    AppleAuthFailedError,
    AppleEmailMissingError,
    canjea,
    codigo_de_la_peticion,
    le_falta_el_nombre,
)
from src.modules.user.application.services.emite_la_sesion import (
    DatosDeLaPeticion,
    EmiteLaSesion,
    SesionEmitida,
)
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.resuelve_la_cuenta_externa import (
    CorreoExternoAusenteError,
    CorreoExternoSinVerificarError,
    CuentaResuelta,
    CuentaYaVinculadaConOtraIdentidadError,
    IdentidadVinculadaAOtraCuentaError,
    ResuelveLaCuentaExterna,
)
from src.modules.user.application.use_cases.register_device_use_case import (
    RegisterDeviceUseCase,
)
from src.modules.user.domain.errors.user_errors import VinculoRepetidoError
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)

__all__ = [
    "AppleAccountLinkedToAnotherAppleError",
    "AppleAuthFailedError",
    "AppleEmailMissingError",
    "AppleEmailNotVerifiedError",
    "AppleLoginUseCase",
]


# Los cuerpos de entrar (ticket u hoja nativa), los únicos con el idioma del alta (ADR-064)
PeticionDeEntrada = AppleTicketLoginRequestDTO | AppleNativeLoginRequestDTO


class AppleEmailNotVerifiedError(ValueError):
    """Apple no verificó el correo y no hay vínculo: ni alta ni vínculo
    (APPLE_EMAIL_NOT_VERIFIED)."""


class AppleAccountLinkedToAnotherAppleError(ValueError):
    """La cuenta verificada de ese correo ya tiene OTRO Apple: nunca se cambia en
    silencio (APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE), como con Google."""


class AppleLoginUseCase:
    """Entrar o darse de alta con Apple: canje, cuenta y sesión."""

    def __init__(
        self,
        uow: UserUnitOfWorkInterface,
        token_service: ITokenService,
        apple: IAppleSignInService,
        sello: ISelloDeVuelta,
        register_device_use_case: RegisterDeviceUseCase,
        aviso_de_nuevo_inicio: IAvisoDeNuevoInicio,
        *,
        security_audit: ISecurityAuditLogger,
        email_service: IEmailService,
        cifrado: ICifradoDeSecretos,
        revocaciones: IntentaLasRevocaciones,
    ):
        self._apple = apple
        self._sello = sello
        # El token recién canjeado de un acceso rechazado, revocado en su propia sesión
        self._revocaciones = revocaciones
        # Con cifrado siempre: Apple da un refresh token que se guarda para revocarlo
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

    async def execute(self, request: PeticionDeEntrada) -> AppleLoginResponseDTO:
        """
        Raises:
            AppleAuthFailedError: Ticket, código o id_token que no valen (o un vínculo
                hecho a la vez por otra petición)
            AppleEmailMissingError: Sin vínculo y sin correo
            AppleEmailNotVerifiedError: Sin vínculo y sin el correo verificado por Apple
            AppleAccountLinkedToAnotherAppleError: La cuenta de ese correo tiene otro Apple
            AccountDeactivatedException: La cuenta está desactivada
        """
        codigo = codigo_de_la_peticion(request, self._sello)
        identidad = await canjea(self._apple, codigo, request.nonce)
        try:
            cuenta, sesion = await self._entra(identidad, request)
        except Exception:
            # Rechazado tras el canje: Apple ya dio un token que nadie va a usar. Se revoca
            # lo mejor posible, en su propia sesión, y el rechazo sale igual
            await self._revocaciones.revoca_el_token_fresco(identidad)
            raise

        return AppleLoginResponseDTO(
            access_token=sesion.access_token,
            refresh_token=sesion.refresh_token,
            csrf_token=sesion.csrf_token,
            user=UserResponseDTO.model_validate(cuenta.user),
            is_new_user=cuenta.es_nueva,
            device_id=sesion.device_id,
            name_missing=le_falta_el_nombre(cuenta.user.first_name, cuenta.user.last_name),
        )

    async def _entra(
        self, identidad: IdentidadExterna, request: PeticionDeEntrada
    ) -> tuple[CuentaResuelta, SesionEmitida]:
        """La cuenta y su sesión, con los rechazos traducidos a los de Apple."""
        try:
            cuenta = await self._resuelve.resuelve(
                identidad,
                ip_address=request.ip_address or "unknown",
                user_agent=request.user_agent or "unknown",
                # El de la web: lo guarda la cuenta que se crea ahora (ADR-064)
                language=idioma_de(request.language),
            )
        except CorreoExternoAusenteError as error:
            raise AppleEmailMissingError("Apple did not provide an email") from error
        except CorreoExternoSinVerificarError as error:
            raise AppleEmailNotVerifiedError("Apple email is not verified") from error
        except CuentaYaVinculadaConOtraIdentidadError as error:
            raise AppleAccountLinkedToAnotherAppleError(
                "Account already linked to another Apple account"
            ) from error
        except (IdentidadVinculadaAOtraCuentaError, VinculoRepetidoError) as error:
            # Un vínculo hecho a la vez por otra petición
            raise AppleAuthFailedError("Apple sign-in failed") from error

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
        return cuenta, sesion
