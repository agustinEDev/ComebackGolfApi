"""
Proveedores de entrar, vincular y desvincular con un proveedor de identidad: Google y
Apple (ADR-060). Salieron de `usuarios` (que llegaba al tope de líneas) y usan sus
piezas comunes (tokens, dispositivo, aviso de nuevo inicio, log de seguridad).

Con Apple apagado, sus rutas responden 404 antes de pedir nada de aquí; si se piden
igual, fallan: un caso de uso de Apple sin Apple no tiene sentido.
"""

from fastapi import Depends

from src.config.dependencies.comun import (
    get_apple_sign_in_service,
    get_cifrado_de_secretos,
    get_email_service,
    get_intenta_las_revocaciones,
    get_sello_de_vuelta,
    get_uow,
)
from src.config.dependencies.usuarios import (
    get_aviso_de_nuevo_inicio_de_sesion,
    get_register_device_use_case,
    get_security_audit_logger,
    get_token_service,
)
from src.modules.user.application.ports.apple_sign_in_service_interface import (
    IAppleSignInService,
)
from src.modules.user.application.ports.aviso_de_nuevo_inicio_port import IAvisoDeNuevoInicio
from src.modules.user.application.ports.cifrado_de_secretos_port import ICifradoDeSecretos
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.google_oauth_service_interface import (
    IGoogleOAuthService,
)
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.ports.sello_de_vuelta_port import ISelloDeVuelta
from src.modules.user.application.ports.token_service_interface import ITokenService
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.use_cases.apple_login_use_case import AppleLoginUseCase
from src.modules.user.application.use_cases.google_login_use_case import GoogleLoginUseCase
from src.modules.user.application.use_cases.link_apple_account_use_case import (
    LinkAppleAccountUseCase,
)
from src.modules.user.application.use_cases.link_google_account_use_case import (
    LinkGoogleAccountUseCase,
)
from src.modules.user.application.use_cases.register_device_use_case import (
    RegisterDeviceUseCase,
)
from src.modules.user.application.use_cases.unlink_apple_account_use_case import (
    UnlinkAppleAccountUseCase,
)
from src.modules.user.application.use_cases.unlink_google_account_use_case import (
    UnlinkGoogleAccountUseCase,
)
from src.modules.user.domain.repositories.user_unit_of_work_interface import (
    UserUnitOfWorkInterface,
)
from src.modules.user.infrastructure.external.google_oauth_service import GoogleOAuthService


def get_google_oauth_service() -> IGoogleOAuthService:
    """Proveedor del servicio de Google OAuth."""
    return GoogleOAuthService()


def get_google_login_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    token_service: ITokenService = Depends(get_token_service),
    google_oauth_service: IGoogleOAuthService = Depends(get_google_oauth_service),
    register_device_use_case: RegisterDeviceUseCase = Depends(get_register_device_use_case),
    aviso: IAvisoDeNuevoInicio = Depends(get_aviso_de_nuevo_inicio_de_sesion),
    security_audit: ISecurityAuditLogger = Depends(get_security_audit_logger),
    email_service: IEmailService = Depends(get_email_service),
    cifrado: ICifradoDeSecretos | None = Depends(get_cifrado_de_secretos),
    revocaciones: IntentaLasRevocaciones = Depends(get_intenta_las_revocaciones),
) -> GoogleLoginUseCase:
    """Proveedor del caso de uso GoogleLoginUseCase."""
    return GoogleLoginUseCase(
        uow,
        token_service,
        google_oauth_service,
        register_device_use_case,
        aviso,
        security_audit=security_audit,
        email_service=email_service,
        cifrado=cifrado,
        revocaciones=revocaciones,
    )


def get_link_google_account_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    google_oauth_service: IGoogleOAuthService = Depends(get_google_oauth_service),
    security_audit: ISecurityAuditLogger = Depends(get_security_audit_logger),
    email_service: IEmailService = Depends(get_email_service),
) -> LinkGoogleAccountUseCase:
    """Proveedor del caso de uso LinkGoogleAccountUseCase."""
    return LinkGoogleAccountUseCase(
        uow, google_oauth_service, security_audit=security_audit, email_service=email_service
    )


def get_unlink_google_account_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    email_service: IEmailService = Depends(get_email_service),
    security_audit: ISecurityAuditLogger = Depends(get_security_audit_logger),
) -> UnlinkGoogleAccountUseCase:
    """Proveedor del caso de uso UnlinkGoogleAccountUseCase."""
    return UnlinkGoogleAccountUseCase(
        uow, email_service=email_service, security_audit=security_audit
    )


def _apple_encendido(
    apple: IAppleSignInService | None,
    sello: ISelloDeVuelta | None,
    cifrado: ICifradoDeSecretos | None,
) -> tuple[IAppleSignInService, ISelloDeVuelta, ICifradoDeSecretos]:
    """Las tres piezas de Apple; sin alguna, Apple está apagado y esto no se debía pedir."""
    if apple is None or sello is None or cifrado is None:
        raise RuntimeError("Sign in with Apple is disabled")
    return apple, sello, cifrado


def get_apple_login_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    token_service: ITokenService = Depends(get_token_service),
    apple: IAppleSignInService | None = Depends(get_apple_sign_in_service),
    sello: ISelloDeVuelta | None = Depends(get_sello_de_vuelta),
    register_device_use_case: RegisterDeviceUseCase = Depends(get_register_device_use_case),
    aviso: IAvisoDeNuevoInicio = Depends(get_aviso_de_nuevo_inicio_de_sesion),
    security_audit: ISecurityAuditLogger = Depends(get_security_audit_logger),
    email_service: IEmailService = Depends(get_email_service),
    cifrado: ICifradoDeSecretos | None = Depends(get_cifrado_de_secretos),
    revocaciones: IntentaLasRevocaciones = Depends(get_intenta_las_revocaciones),
) -> AppleLoginUseCase:
    """Proveedor de entrar con Apple (ADR-060)."""
    servicio, sello_, cifrado_ = _apple_encendido(apple, sello, cifrado)
    return AppleLoginUseCase(
        uow,
        token_service,
        servicio,
        sello_,
        register_device_use_case,
        aviso,
        security_audit=security_audit,
        email_service=email_service,
        cifrado=cifrado_,
        revocaciones=revocaciones,
    )


def get_link_apple_account_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    apple: IAppleSignInService | None = Depends(get_apple_sign_in_service),
    sello: ISelloDeVuelta | None = Depends(get_sello_de_vuelta),
    cifrado: ICifradoDeSecretos | None = Depends(get_cifrado_de_secretos),
    security_audit: ISecurityAuditLogger = Depends(get_security_audit_logger),
    email_service: IEmailService = Depends(get_email_service),
    revocaciones: IntentaLasRevocaciones = Depends(get_intenta_las_revocaciones),
) -> LinkAppleAccountUseCase:
    """Proveedor de vincular Apple (ADR-060)."""
    servicio, sello_, cifrado_ = _apple_encendido(apple, sello, cifrado)
    return LinkAppleAccountUseCase(
        uow,
        servicio,
        sello_,
        cifrado_,
        revocaciones,
        security_audit=security_audit,
        email_service=email_service,
    )


def get_unlink_apple_account_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    revocaciones: IntentaLasRevocaciones = Depends(get_intenta_las_revocaciones),
    email_service: IEmailService = Depends(get_email_service),
    security_audit: ISecurityAuditLogger = Depends(get_security_audit_logger),
) -> UnlinkAppleAccountUseCase:
    """Proveedor de desvincular Apple (ADR-060), con la revocación al momento."""
    return UnlinkAppleAccountUseCase(
        uow, revocaciones, email_service=email_service, security_audit=security_audit
    )
