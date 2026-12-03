"""
Google Auth Routes - Infrastructure Layer

Endpoints para autenticación con Google OAuth:
- POST /google: Login/registro con Google (público)
- POST /reauthenticate: la marca de 5 minutos, con la contraseña o el código del correo
- POST /reauthenticate/code: el código por correo de las cuentas sin contraseña (ADR-061)
- POST /google/link: Vincular cuenta Google (auth requerida)
- DELETE /google/unlink: Desvincular cuenta Google (auth requerida)
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse

from src.config.dependencies import (
    get_current_user,
    get_google_login_use_case,
    get_link_google_account_use_case,
    get_reauthenticate_use_case,
    get_request_reauthentication_code_use_case,
    get_unlink_google_account_use_case,
)
from src.config.rate_limit import (
    GOOGLE_LOGIN_LIMIT,
    REAUTHENTICATION_CODE_LIMIT,
    get_client_identifier,
    limiter,
)
from src.config.settings import settings
from src.modules.user.application.dto.oauth_dto import (
    GoogleLoginRequestDTO,
    GoogleLoginResponseDTO,
    LinkGoogleAccountRequestDTO,
    LinkGoogleAccountResponseDTO,
    ReauthenticateRequestDTO,
    ReauthenticateResponseDTO,
    RequestReauthenticationCodeResponseDTO,
    UnlinkGoogleAccountRequestDTO,
    UnlinkGoogleAccountResponseDTO,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.use_cases.google_login_use_case import (
    GoogleAccountLinkedToAnotherGoogleError,
    GoogleEmailNotVerifiedError,
    GoogleLoginUseCase,
)
from src.modules.user.application.use_cases.link_google_account_use_case import (
    GoogleLinkNeedsVerifiedEmailError,
    LinkGoogleAccountUseCase,
    ReauthenticationRequiredError,
)
from src.modules.user.application.use_cases.reauthenticate_use_case import (
    AccountWithoutPasswordError,
    InvalidReauthenticationCodeError,
    ReauthenticateUseCase,
)
from src.modules.user.application.use_cases.request_reauthentication_code_use_case import (
    ReauthenticationCodeNotSentError,
    ReauthenticationEmailUnreachableError,
    ReauthenticationNeedsVerifiedEmailError,
    RequestReauthenticationCodeUseCase,
)
from src.modules.user.application.use_cases.unlink_google_account_use_case import (
    UnlinkGoogleAccountUseCase,
)
from src.modules.user.domain.errors.user_errors import InvalidCredentialsError, UserNotFoundError
from src.modules.user.domain.exceptions import (
    AccountDeactivatedException,
    AccountHasPasswordError,
)
from src.modules.user.infrastructure.api.v1.codigos_de_cuenta import (
    CURRENT_PASSWORD_INCORRECT,
)
from src.modules.user.infrastructure.api.v1.codigos_de_reautenticacion import (
    ACCOUNT_HAS_PASSWORD,
    ACCOUNT_WITHOUT_PASSWORD,
    INVALID_REAUTHENTICATION_CODE,
    REAUTHENTICATION_CODE_NOT_SENT,
    REAUTHENTICATION_EMAIL_UNREACHABLE,
    REAUTHENTICATION_NEEDS_VERIFIED_EMAIL,
    REAUTHENTICATION_REQUIRED,
    TEXTOS_DE_LA_REAUTENTICACION,
)
from src.modules.user.infrastructure.api.v1.cookie_de_dispositivo import (
    es_la_app_instalada,
    ids_validos_de_la_cookie,
    pon_la_cookie_de_dispositivo,
)
from src.modules.user.infrastructure.api.v1.cuenta_desactivada import (
    ACCOUNT_DEACTIVATED,
    TEXTO as TEXTO_DE_CUENTA_DESACTIVADA,
)
from src.modules.user.infrastructure.api.v1.limite_de_seguridad import (
    DEMASIADOS_CAMBIOS,
    cabe_otro_cambio,
    demasiados,
)
from src.modules.user.infrastructure.security import reautenticacion
from src.shared.infrastructure.api.respuesta_con_codigo import respuesta_con_codigo
from src.shared.infrastructure.http.http_context_validator import (
    cloudflare_client_country,
    get_trusted_client_ip,
    get_user_agent,
)
from src.shared.infrastructure.security.cookie_handler import (
    get_device_id_cookie_name,
    set_auth_cookie,
    set_csrf_cookie,
    set_refresh_token_cookie,
)

logger = logging.getLogger(__name__)
GOOGLE_EMAIL_NOT_VERIFIED = "GOOGLE_EMAIL_NOT_VERIFIED"
GOOGLE_LINK_NEEDS_VERIFIED_EMAIL = "GOOGLE_LINK_NEEDS_VERIFIED_EMAIL"
GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE = "GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE"
_TEXTOS_DE_GOOGLE = {
    GOOGLE_LINK_NEEDS_VERIFIED_EMAIL: "Verify your email before linking a Google account.",
    ACCOUNT_DEACTIVATED: TEXTO_DE_CUENTA_DESACTIVADA,
    GOOGLE_EMAIL_NOT_VERIFIED: (
        "Your Google account email is not verified. Verify it with Google, or sign up "
        "with your email and a password."
    ),
    GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE: (
        "This account is already linked to another Google account. Sign in with your "
        "email and password, unlink the old Google account from your profile, then link "
        'this one. If you have no password, create one with "Forgot password".'
    ),
}

router = APIRouter()


@router.post(
    "/google",
    response_model=GoogleLoginResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Login/registro con Google",
    description="Autentica o registra un usuario usando Google OAuth. Público.",
    tags=["Authentication"],
    # Sus dos códigos, en el esquema (#750 punto 1)
    responses={
        400: {"description": "error_code GOOGLE_EMAIL_NOT_VERIFIED: Google no verificó el correo"},
        403: {"description": "error_code ACCOUNT_DEACTIVATED: cuenta desactivada"},
        409: {
            "description": (
                "error_code GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE: la cuenta de ese correo "
                "ya tiene otro Google vinculado"
            )
        },
    },
)
@limiter.limit(GOOGLE_LOGIN_LIMIT, key_func=get_client_identifier)
async def google_login(
    request: Request,
    response: Response,
    login_data: GoogleLoginRequestDTO,
    use_case: GoogleLoginUseCase = Depends(get_google_login_use_case),
):
    """Login o registro con Google OAuth."""
    # Inyectar contexto HTTP
    login_data.ip_address = get_trusted_client_ip(
        request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
    )
    login_data.user_agent = get_user_agent(request)

    device_id_cookie_name = get_device_id_cookie_name()
    login_data.device_id_from_cookie = ids_validos_de_la_cookie(
        request.cookies.get(device_id_cookie_name)
    )
    login_data.installed_app = es_la_app_instalada(request)
    login_data.country_code = cloudflare_client_country(request)

    # Sin 423: el bloqueo por fallos de contraseña no frena a Google (BE #732)
    try:
        login_response = await use_case.execute(login_data)
    except GoogleEmailNotVerifiedError:
        # Sin el correo verificado por Google, ni alta ni vínculo: con su código, para
        # que la app diga qué hacer en su idioma
        return respuesta_con_codigo(
            status.HTTP_400_BAD_REQUEST,
            _TEXTOS_DE_GOOGLE,
            GOOGLE_EMAIL_NOT_VERIFIED,
        )
    except GoogleAccountLinkedToAnotherGoogleError:
        # Ya tiene otro Google: nunca se cambia en silencio. Con su código, para que la
        # app explique cómo cambiarlo (contraseña, quitar el de antes, vincular el nuevo)
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT,
            _TEXTOS_DE_GOOGLE,
            GOOGLE_ACCOUNT_LINKED_TO_ANOTHER_GOOGLE,
        )
    except AccountDeactivatedException:
        # El mismo texto que el login con contraseña (BE #744), con su código: la app
        # dice que está desactivada en vez de invitar a reintentar
        return respuesta_con_codigo(
            status.HTTP_403_FORBIDDEN, _TEXTOS_DE_GOOGLE, ACCOUNT_DEACTIVATED
        )
    except ValueError as e:
        error_msg = str(e)
        # Map known errors to safe client-facing messages
        safe_messages = {
            "Invalid or expired Google authorization code": "Invalid or expired Google authorization code",
            "Google did not return an access token": "Google authentication failed",
            "Failed to retrieve user information from Google": "Google authentication failed",
            "Google user info is missing required fields (sub, email)": "Google authentication failed",
        }
        detail = safe_messages.get(error_msg, "Google authentication failed")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        ) from e

    # Set cookies (same as email login)
    set_auth_cookie(response, login_response.access_token)
    set_refresh_token_cookie(response, login_response.refresh_token)
    set_csrf_cookie(response, login_response.csrf_token)

    # Siempre: la renueva y deja este dispositivo delante (BE #737)
    pon_la_cookie_de_dispositivo(response, login_response.device_id, request)

    return login_response


@router.post(
    "/reauthenticate",
    response_model=ReauthenticateResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Confirmar que es el dueño (contraseña o código del correo)",
    description=(
        "Con `password` (cuentas con contraseña) o con `code` (sin contraseña: el de POST "
        "/auth/reauthenticate/code, ADR-061), exactamente uno (422 si no), deja una marca de "
        "5 minutos (cookie httpOnly, Path /api/v1/auth) que piden vincular y desvincular "
        "Google y Apple (BE #753, ADR-060). El código vale una vez. Los intentos cuentan en "
        "el límite de seguridad del usuario (429 TOO_MANY_SECURITY_CHANGES)."
    ),
    tags=["Authentication"],
    responses={
        400: {"description": "`error_code` INVALID_REAUTHENTICATION_CODE."},
        401: {
            "description": "`error_code` CURRENT_PASSWORD_INCORRECT; sin código, la sesión "
            "no es válida (o la cuenta ya no está)."
        },
        409: {
            "description": "`error_code` ACCOUNT_WITHOUT_PASSWORD (llegó `password` a una "
            "cuenta sin ella) o ACCOUNT_HAS_PASSWORD (llegó `code` a una con ella)."
        },
        429: {"description": "`error_code` TOO_MANY_SECURITY_CHANGES."},
    },
)
async def reauthenticate(
    request: Request,
    datos: ReauthenticateRequestDTO,
    response: Response,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: ReauthenticateUseCase = Depends(get_reauthenticate_use_case),
):
    """Comprueba la contraseña actual o el código, y deja la marca para vincular."""
    user_id = str(current_user.id)
    # Cada intento prueba una contraseña: el mismo límite que Seguridad
    if not cabe_otro_cambio(user_id):
        return demasiados(DEMASIADOS_CAMBIOS)
    try:
        # La red, siempre desde la petición: lo que mande el cliente no cuenta
        datos.ip_address = get_trusted_client_ip(
            request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
        )
        datos.user_agent = get_user_agent(request)
        await use_case.execute(datos, user_id)
    except InvalidCredentialsError:
        return respuesta_con_codigo(
            status.HTTP_401_UNAUTHORIZED,
            TEXTOS_DE_LA_REAUTENTICACION,
            CURRENT_PASSWORD_INCORRECT,
        )
    except AccountWithoutPasswordError:
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT, TEXTOS_DE_LA_REAUTENTICACION, ACCOUNT_WITHOUT_PASSWORD
        )
    except AccountHasPasswordError:
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT, TEXTOS_DE_LA_REAUTENTICACION, ACCOUNT_HAS_PASSWORD
        )
    except InvalidReauthenticationCodeError:
        return respuesta_con_codigo(
            status.HTTP_400_BAD_REQUEST,
            TEXTOS_DE_LA_REAUTENTICACION,
            INVALID_REAUTHENTICATION_CODE,
        )
    except UserNotFoundError as error:
        # La sesión es de una cuenta que ya no está: como sin sesión
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        ) from error
    reautenticacion.pon_la_cookie(response, reautenticacion.emite(user_id))
    return ReauthenticateResponseDTO(expires_in=int(reautenticacion.DURACION.total_seconds()))


@router.post(
    "/reauthenticate/code",
    response_model=RequestReauthenticationCodeResponseDTO,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Pedir el código para confirmar sin contraseña",
    description=(
        "Solo para cuentas sin contraseña (solo Google o Apple) con el correo verificado "
        "(ADR-061): manda al correo de la cuenta un código de 6 cifras que vale 10 minutos, "
        "se anula al quinto fallo y sirve una vez. Pedir otro anula el anterior, pero solo si "
        "el correo sale (si no, sigue valiendo el de antes). Es independiente del código de "
        "borrar la cuenta: ni lo anula ni lo gasta. Se canjea en POST /auth/reauthenticate con "
        "`code`. Límite: 3 por hora y usuario."
    ),
    tags=["Authentication"],
    responses={
        403: {
            "description": "`error_code` REAUTHENTICATION_NEEDS_VERIFIED_EMAIL (el correo de "
            "la cuenta sin verificar) o TERMS_NOT_ACCEPTED; o el CSRF."
        },
        409: {
            "description": "`error_code` ACCOUNT_HAS_PASSWORD (se confirma con ella) o "
            "REAUTHENTICATION_EMAIL_UNREACHABLE (su correo es un reenvío de Apple con el "
            "reenvío desactivado: no llegaría)."
        },
        429: {"description": "Demasiadas peticiones (3 por hora y usuario)."},
        502: {"description": "`error_code` REAUTHENTICATION_CODE_NOT_SENT: el correo no salió."},
    },
)
@limiter.limit(REAUTHENTICATION_CODE_LIMIT)  # por usuario
async def request_reauthentication_code(
    request: Request,  # noqa: ARG001 - Required by SlowAPI for rate limiting
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: RequestReauthenticationCodeUseCase = Depends(
        get_request_reauthentication_code_use_case
    ),
):
    """Manda el código a la cuenta con sesión, si no tiene contraseña."""
    try:
        return await use_case.execute(str(current_user.id))
    except AccountHasPasswordError:
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT, TEXTOS_DE_LA_REAUTENTICACION, ACCOUNT_HAS_PASSWORD
        )
    except ReauthenticationEmailUnreachableError:
        return respuesta_con_codigo(
            status.HTTP_409_CONFLICT,
            TEXTOS_DE_LA_REAUTENTICACION,
            REAUTHENTICATION_EMAIL_UNREACHABLE,
        )
    except ReauthenticationNeedsVerifiedEmailError:
        return respuesta_con_codigo(
            status.HTTP_403_FORBIDDEN,
            TEXTOS_DE_LA_REAUTENTICACION,
            REAUTHENTICATION_NEEDS_VERIFIED_EMAIL,
        )
    except ReauthenticationCodeNotSentError:
        return respuesta_con_codigo(
            status.HTTP_502_BAD_GATEWAY,
            TEXTOS_DE_LA_REAUTENTICACION,
            REAUTHENTICATION_CODE_NOT_SENT,
        )
    except UserNotFoundError as error:
        # La sesión es de una cuenta que ya no está: como sin sesión
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Not authenticated"
        ) from error


@router.post(
    "/google/link",
    response_model=LinkGoogleAccountResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Vincular cuenta Google",
    description="Vincula una cuenta de Google al usuario autenticado.",
    tags=["Authentication"],
    responses={
        400: {"description": "Código de Google inválido, o ya vinculada (a él o a otra cuenta)."},
        403: {
            "description": (
                "`error_code` REAUTHENTICATION_REQUIRED (falta la marca de "
                "/auth/reauthenticate: con la contraseña o, sin ella, con el código del "
                "correo) o GOOGLE_LINK_NEEDS_VERIFIED_EMAIL (el correo de la cuenta sin verificar)."
            )
        },
    },
)
async def link_google_account(
    request: Request,
    response: Response,
    link_data: LinkGoogleAccountRequestDTO,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: LinkGoogleAccountUseCase = Depends(get_link_google_account_use_case),
):
    """Vincula cuenta Google a usuario autenticado."""
    user_id = str(current_user.id)
    # Todas las que traiga: durante el cambio de ruta pueden llegar dos (ADR-060)
    marcas = reautenticacion.marcas_de(request)
    try:
        # El caso de uso lo deja en el log de seguridad, con la red (#750 punto 3).
        # Siempre desde la petición: lo que mande el cliente no cuenta
        link_data.ip_address = get_trusted_client_ip(
            request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
        )
        link_data.user_agent = get_user_agent(request)
        # Gastada al empezar, de una vez: una sola vez, aunque el navegador no borrara
        # la cookie, y sin que dos vínculos a la vez pasen los dos
        reautenticado = reautenticacion.gasta_la_que_valga(marcas, user_id)
        vinculado = await use_case.execute(link_data, user_id, reautenticado=reautenticado)
        reautenticacion.borra_la_cookie(response)
        return vinculado
    except ReauthenticationRequiredError:
        return respuesta_con_codigo(
            status.HTTP_403_FORBIDDEN, TEXTOS_DE_LA_REAUTENTICACION, REAUTHENTICATION_REQUIRED
        )
    except GoogleLinkNeedsVerifiedEmailError:
        # Sin el correo verificado, sin Google: con su código, para que la app diga
        # qué hacer en su idioma
        return respuesta_con_codigo(
            status.HTTP_403_FORBIDDEN, _TEXTOS_DE_GOOGLE, GOOGLE_LINK_NEEDS_VERIFIED_EMAIL
        )
    except ValueError as e:
        error_msg = str(e)
        safe_messages = {
            "This Google account is already linked to another user": error_msg,
            "You already have a Google account linked": error_msg,
            "Invalid or expired Google authorization code": "Invalid or expired Google authorization code",
        }
        detail = safe_messages.get(error_msg, "Failed to link Google account")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        ) from e


@router.delete(
    "/google/unlink",
    response_model=UnlinkGoogleAccountResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Desvincular cuenta Google",
    description="Desvincula la cuenta de Google del usuario autenticado.",
    tags=["Authentication"],
    responses={
        400: {
            "description": "No hay Google vinculado, o es el único método para entrar "
            "(ni contraseña ni Apple: antes hay que poner una contraseña), u otro fallo."
        },
        403: {
            "description": "`error_code` REAUTHENTICATION_REQUIRED (falta la marca de "
            "/auth/reauthenticate, o ya se usó o caducó) o TERMS_NOT_ACCEPTED (faltan los "
            "Términos vigentes), o falla el CSRF."
        },
    },
)
async def unlink_google_account(
    request: Request,
    response: Response,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: UnlinkGoogleAccountUseCase = Depends(get_unlink_google_account_use_case),
) -> UnlinkGoogleAccountResponseDTO | JSONResponse:
    """Desvincula cuenta Google de usuario autenticado."""
    user_id = str(current_user.id)
    # Todas las que traiga: durante el cambio de ruta pueden llegar dos (ADR-060)
    marcas = reautenticacion.marcas_de(request)
    try:
        # La marca se gasta al empezar, como al vincular: una sola vez, aunque luego falle
        # (D3, tabla aprobada el 8 nov 2026)
        reautenticado = reautenticacion.gasta_la_que_valga(marcas, user_id)
        # Al log de seguridad con la red de la petición, como al vincular
        desvinculado = await use_case.execute(
            UnlinkGoogleAccountRequestDTO(
                user_id=user_id,
                # Una IPv6 con zona ya llega como None (validate_ip_address): no tumba la
                # petición con la marca ya gastada (CodeRabbit en #765)
                ip_address=get_trusted_client_ip(
                    request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
                ),
                user_agent=get_user_agent(request),
            ),
            reautenticado=reautenticado,
        )
        reautenticacion.borra_la_cookie(response)
        return desvinculado
    except ReauthenticationRequiredError:
        return respuesta_con_codigo(
            status.HTTP_403_FORBIDDEN, TEXTOS_DE_LA_REAUTENTICACION, REAUTHENTICATION_REQUIRED
        )
    except ValueError as e:
        error_msg = str(e)
        safe_messages = {
            "No Google account linked to this user": error_msg,
            "Cannot unlink Google account: it is your only authentication method. Set a password first.": error_msg,
        }
        detail = safe_messages.get(error_msg, "Failed to unlink Google account")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=detail,
        ) from e
