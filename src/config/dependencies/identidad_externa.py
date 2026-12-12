"""
Proveedores de entrar, vincular y desvincular con un proveedor de identidad: Google y
Apple (ADR-060). Salieron de `usuarios` (que llegaba al tope de líneas) y usan sus
piezas comunes (tokens, dispositivo, aviso de nuevo inicio, log de seguridad).

Con Apple apagado, sus rutas responden 404 antes de pedir nada de aquí; si se piden
igual, fallan: un caso de uso de Apple sin Apple no tiene sentido.
"""

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from src.config.dependencies.comun import (
    get_actividad_de_la_cuenta,
    get_activity_units_of_work,
    get_anonimiza_la_cuenta,
    get_apple_sign_in_service,
    get_buzon_de_avisos,
    get_buzon_de_la_app,
    get_cifrado_de_secretos,
    get_claves_de_apple,
    get_competition_uow,
    get_email_service,
    get_intenta_las_revocaciones,
    get_publish_round_achievements_use_case,
    get_publish_tournament_achievements_use_case,
    get_purge_trashed_quick_matches_use_case,
    get_quick_match_activity,
    get_quick_match_uow,
    get_sello_de_vuelta,
    get_social_uow,
    get_uow,
)
from src.config.dependencies.usuarios import (
    get_aviso_de_nuevo_inicio_de_sesion,
    get_register_device_use_case,
    get_security_audit_logger,
    get_token_service,
)
from src.config.settings import settings
from src.modules.quick_match.application.use_cases.purge_trashed_quick_matches_use_case import (
    PurgeTrashedQuickMatchesUseCase,
)
from src.modules.user.application.ports.apple_sign_in_service_interface import (
    IAppleSignInService,
)
from src.modules.user.application.ports.aviso_de_nuevo_inicio_port import IAvisoDeNuevoInicio
from src.modules.user.application.ports.buzon_de_la_app_port import IBuzonDeLaApp
from src.modules.user.application.ports.cifrado_de_secretos_port import ICifradoDeSecretos
from src.modules.user.application.ports.email_service_interface import IEmailService
from src.modules.user.application.ports.google_oauth_service_interface import (
    IGoogleOAuthService,
)
from src.modules.user.application.ports.notificaciones_de_apple_port import (
    ILectorDeAvisosDeApple,
)
from src.modules.user.application.ports.security_audit_interface import ISecurityAuditLogger
from src.modules.user.application.ports.sello_de_vuelta_port import ISelloDeVuelta
from src.modules.user.application.ports.token_service_interface import ITokenService
from src.modules.user.application.services.anonimiza_la_cuenta import AnonimizaLaCuenta
from src.modules.user.application.services.borrado_por_apple import BorradoPorApple
from src.modules.user.application.services.intenta_las_revocaciones import (
    IntentaLasRevocaciones,
)
from src.modules.user.application.services.remata_el_borrado import RemataElBorrado
from src.modules.user.application.use_cases.apple_login_use_case import AppleLoginUseCase
from src.modules.user.application.use_cases.google_login_use_case import GoogleLoginUseCase
from src.modules.user.application.use_cases.handle_apple_notification_use_case import (
    HandleAppleNotificationUseCase,
)
from src.modules.user.application.use_cases.link_apple_account_use_case import (
    LinkAppleAccountUseCase,
)
from src.modules.user.application.use_cases.link_google_account_use_case import (
    LinkGoogleAccountUseCase,
)
from src.modules.user.application.use_cases.register_device_use_case import (
    RegisterDeviceUseCase,
)
from src.modules.user.application.use_cases.request_reauthentication_code_use_case import (
    RequestReauthenticationCodeUseCase,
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
from src.modules.user.infrastructure.external.avisos_de_apple import LectorDeAvisosDeApple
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


def get_request_reauthentication_code_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    email_service: IEmailService = Depends(get_email_service),
) -> RequestReauthenticationCodeUseCase:
    """Proveedor del código por correo para reautenticarse sin contraseña (ADR-061)."""
    return RequestReauthenticationCodeUseCase(uow, email_service)


# Uno por proceso: guarda las claves públicas de Apple (24 h)
_lector_de_avisos: dict[str, ILectorDeAvisosDeApple] = {}


def get_lector_de_avisos_de_apple() -> ILectorDeAvisosDeApple:
    """
    El lector de los avisos de Apple (ADR-062), uno por proceso. Con Apple apagado, su
    ruta responde 404 antes de pedirlo; si se pide igual, falla.
    """
    if not settings.apple_habilitado:
        raise RuntimeError("Sign in with Apple is disabled")
    if "uno" not in _lector_de_avisos:
        # Apple los manda al App ID principal (el bundle id); el Services ID, por si acaso
        _lector_de_avisos["uno"] = LectorDeAvisosDeApple(
            (settings.APPLE_BUNDLE_ID.strip(), settings.APPLE_SERVICES_ID.strip()),
            # El mismo cliente del JWKS que el inicio de sesión: una caché, una espera
            claves=get_claves_de_apple(),
        )
    return _lector_de_avisos["uno"]


def get_borrado_por_apple(
    anonimiza: AnonimizaLaCuenta = Depends(get_anonimiza_la_cuenta),
    email_service: IEmailService = Depends(get_email_service),
    buzon: IBuzonDeLaApp = Depends(get_buzon_de_la_app),
    security_audit: ISecurityAuditLogger = Depends(get_security_audit_logger),
    quick_match_purge: PurgeTrashedQuickMatchesUseCase = Depends(
        get_purge_trashed_quick_matches_use_case
    ),
    revocaciones: IntentaLasRevocaciones = Depends(get_intenta_las_revocaciones),
) -> BorradoPorApple:
    """El borrado de la cuenta que solo entraba con Apple, como el de su dueño (ADR-062)."""
    return BorradoPorApple(
        anonimiza,
        RemataElBorrado(
            email_service=email_service,
            buzon=buzon,
            security_audit=security_audit,
            quick_match_purge=quick_match_purge,
            revocaciones=revocaciones,
        ),
    )


def borrado_por_apple_en_sesiones_propias(
    sesion: AsyncSession, sesion_de_actividad: AsyncSession, sesion_de_revocaciones: AsyncSession
) -> BorradoPorApple:
    """
    El borrado por Apple fuera de una petición (la vuelta diaria de las pendientes), con
    las mismas piezas que `get_borrado_por_apple` sobre las sesiones que se le dan.
    """
    quick_match_uow = get_quick_match_uow(sesion)
    uows = get_activity_units_of_work(sesion_de_actividad)
    return get_borrado_por_apple(
        anonimiza=get_anonimiza_la_cuenta(
            # Con el buzón de esta sesión: el número de quien organiza, al retirarle una
            # solicitud (sin él quedaba el `Depends` del parámetro y el borrado fallaba)
            get_actividad_de_la_cuenta(
                get_competition_uow(sesion), quick_match_uow, buzon=get_buzon_de_avisos(sesion)
            ),
            sesion,
        ),
        email_service=get_email_service(),
        buzon=get_buzon_de_la_app(),
        security_audit=get_security_audit_logger(),
        quick_match_purge=get_purge_trashed_quick_matches_use_case(
            quick_match_uow,
            get_uow(sesion),
            get_quick_match_activity(
                get_social_uow(sesion),
                uows,
                get_publish_round_achievements_use_case(uows),
                get_publish_tournament_achievements_use_case(uows),
                get_buzon_de_avisos(sesion),
            ),
        ),
        revocaciones=get_intenta_las_revocaciones(
            sesion_de_revocaciones, get_apple_sign_in_service(), get_cifrado_de_secretos()
        ),
    )


def get_handle_apple_notification_use_case(
    uow: UserUnitOfWorkInterface = Depends(get_uow),
    lector: ILectorDeAvisosDeApple = Depends(get_lector_de_avisos_de_apple),
    revocaciones: IntentaLasRevocaciones = Depends(get_intenta_las_revocaciones),
    borrado: BorradoPorApple = Depends(get_borrado_por_apple),
    email_service: IEmailService = Depends(get_email_service),
    security_audit: ISecurityAuditLogger = Depends(get_security_audit_logger),
) -> HandleAppleNotificationUseCase:
    """Proveedor de atender los avisos de Apple (ADR-062)."""
    return HandleAppleNotificationUseCase(
        uow,
        lector,
        revocaciones,
        borrado,
        email_service=email_service,
        security_audit=security_audit,
    )
