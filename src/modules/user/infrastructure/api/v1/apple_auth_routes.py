"""
Apple Auth Routes - Infrastructure Layer (ADR-060)

- POST /apple: entrar o darse de alta con el ticket de la vuelta (público, sin CSRF)
- POST /apple/native: lo mismo desde la hoja nativa de iOS (público, sin CSRF)
- POST /apple/link y /apple/native/link: vincular Apple (sesión, CSRF y la marca de
  /auth/reauthenticate: con la contraseña o, sin ella, con el código del correo, ADR-061)
- DELETE /apple/unlink: desvincular Apple (sesión, CSRF y la marca), y revocar su token

Los errores, con su `error_code` y un texto fijo en inglés, como los de Google. Con Apple
apagado, todas responden 404.
"""

from fastapi import APIRouter, Depends, Request, Response, status
from fastapi.responses import JSONResponse

from src.config.dependencies import (
    get_apple_login_use_case,
    get_current_user,
    get_link_apple_account_use_case,
    get_unlink_apple_account_use_case,
)
from src.config.rate_limit import (
    APPLE_LINK_LIMIT,
    APPLE_LOGIN_LIMIT,
    APPLE_UNLINK_LIMIT,
    get_client_identifier,
    limiter,
)
from src.config.settings import settings
from src.modules.user.application.dto.apple_dto import (
    AppleLoginResponseDTO,
    AppleNativeLoginRequestDTO,
    AppleNativeRequestDTO,
    AppleTicketLoginRequestDTO,
    AppleTicketRequestDTO,
    LinkAppleAccountResponseDTO,
    UnlinkAppleAccountRequestDTO,
    UnlinkAppleAccountResponseDTO,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.exceptions import ReauthenticationRequiredError
from src.modules.user.application.use_cases.apple_login_use_case import (
    AppleAccountLinkedToAnotherAppleError,
    AppleAuthFailedError,
    AppleEmailMissingError,
    AppleEmailNotVerifiedError,
    AppleLoginUseCase,
)
from src.modules.user.application.use_cases.link_apple_account_use_case import (
    AppleAlreadyLinkedError,
    AppleAlreadyLinkedToAnotherAccountError,
    AppleLinkNeedsVerifiedEmailError,
    LinkAppleAccountUseCase,
)
from src.modules.user.application.use_cases.unlink_apple_account_use_case import (
    AppleOnlySignInMethodError,
    UnlinkAppleAccountUseCase,
)
from src.modules.user.domain.exceptions import AccountDeactivatedException
from src.modules.user.infrastructure.api.v1.apple_activado import apple_activado
from src.modules.user.infrastructure.api.v1.codigos_de_reautenticacion import (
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

APPLE_AUTH_FAILED = "APPLE_AUTH_FAILED"
APPLE_EMAIL_MISSING = "APPLE_EMAIL_MISSING"
APPLE_EMAIL_NOT_VERIFIED = "APPLE_EMAIL_NOT_VERIFIED"
APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE = "APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE"
APPLE_LINK_NEEDS_VERIFIED_EMAIL = "APPLE_LINK_NEEDS_VERIFIED_EMAIL"
APPLE_ALREADY_LINKED = "APPLE_ALREADY_LINKED"
APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT = "APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT"
APPLE_NOT_LINKED = "APPLE_NOT_LINKED"
APPLE_ONLY_SIGN_IN_METHOD = "APPLE_ONLY_SIGN_IN_METHOD"

TEXTOS_DE_APPLE = {
    APPLE_AUTH_FAILED: "Apple sign-in failed or expired. Try again.",
    APPLE_EMAIL_MISSING: (
        "Apple did not share an email. Sign in again with Apple and share your email, "
        "or sign up with your email and a password."
    ),
    APPLE_EMAIL_NOT_VERIFIED: (
        "Your Apple account email is not verified. Verify it with Apple, or sign up with "
        "your email and a password."
    ),
    APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE: (
        "This account is already linked to another Apple account. Sign in with your email "
        "and password, unlink the old Apple account from your profile, then link this one. "
        'If you have no password, create one with "Forgot password".'
    ),
    APPLE_LINK_NEEDS_VERIFIED_EMAIL: "Verify your email before linking an Apple account.",
    APPLE_ALREADY_LINKED: "You already have an Apple account linked.",
    APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT: (
        "This Apple account is already linked to another user."
    ),
    APPLE_NOT_LINKED: "No Apple account is linked to this user.",
    APPLE_ONLY_SIGN_IN_METHOD: (
        "Apple is your only way to sign in. Set a password before unlinking it."
    ),
    ACCOUNT_DEACTIVATED: TEXTO_DE_CUENTA_DESACTIVADA,
}

router = APIRouter(dependencies=[Depends(apple_activado)])

_RESPUESTAS_DEL_LOGIN: dict[int | str, dict] = {
    400: {
        "description": (
            "`error_code` APPLE_AUTH_FAILED (ticket caducado o manipulado, nonce que no "
            "casa, código que Apple no canjea), APPLE_EMAIL_MISSING (sin vínculo y sin "
            "correo) o APPLE_EMAIL_NOT_VERIFIED"
        )
    },
    403: {"description": "`error_code` ACCOUNT_DEACTIVATED"},
    404: {"description": "Apple no está configurado"},
    409: {
        "description": (
            "`error_code` APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE: la cuenta de ese correo ya "
            "tiene otro Apple vinculado"
        )
    },
    429: {"description": "Demasiados intentos desde esta red"},
}
_RESPUESTAS_DEL_VINCULO: dict[int | str, dict] = {
    400: {"description": "`error_code` APPLE_AUTH_FAILED o APPLE_EMAIL_MISSING"},
    403: {
        "description": (
            "`error_code` REAUTHENTICATION_REQUIRED (falta la marca de /auth/reauthenticate: "
            "con la contraseña o, sin ella, con el código del correo) o "
            "APPLE_LINK_NEEDS_VERIFIED_EMAIL; o el CSRF"
        )
    },
    404: {"description": "Apple no está configurado"},
    409: {
        "description": (
            "`error_code` APPLE_ALREADY_LINKED (ya tiene un Apple) o "
            "APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT (ese Apple es de otra cuenta)"
        )
    },
    429: {"description": "Demasiados intentos de este usuario (10 por hora)"},
}


def _error(codigo: str, estado: int) -> JSONResponse:
    return respuesta_con_codigo(estado, TEXTOS_DE_APPLE, codigo)


def _con_la_peticion(datos: AppleTicketRequestDTO | AppleNativeRequestDTO, request: Request):
    """La red, el agente, el dispositivo y el país, siempre de la petición."""
    datos.ip_address = get_trusted_client_ip(
        request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
    )
    datos.user_agent = get_user_agent(request)
    datos.device_id_from_cookie = ids_validos_de_la_cookie(
        request.cookies.get(get_device_id_cookie_name())
    )
    datos.installed_app = es_la_app_instalada(request)
    datos.country_code = cloudflare_client_country(request)


async def _entra(
    request: Request,
    response: Response,
    datos: AppleTicketLoginRequestDTO | AppleNativeLoginRequestDTO,
    use_case: AppleLoginUseCase,
) -> AppleLoginResponseDTO | JSONResponse:
    """Lo común de entrar con ticket o desde la hoja nativa: errores y cookies."""
    _con_la_peticion(datos, request)
    try:
        sesion = await use_case.execute(datos)
    except AppleEmailMissingError:
        return _error(APPLE_EMAIL_MISSING, status.HTTP_400_BAD_REQUEST)
    except AppleEmailNotVerifiedError:
        return _error(APPLE_EMAIL_NOT_VERIFIED, status.HTTP_400_BAD_REQUEST)
    except AppleAccountLinkedToAnotherAppleError:
        return _error(APPLE_ACCOUNT_LINKED_TO_ANOTHER_APPLE, status.HTTP_409_CONFLICT)
    except AccountDeactivatedException:
        return _error(ACCOUNT_DEACTIVATED, status.HTTP_403_FORBIDDEN)
    except (AppleAuthFailedError, ValueError):
        # Ticket, código, id_token o una cuenta que cambió a la vez: sin decir cuál
        return _error(APPLE_AUTH_FAILED, status.HTTP_400_BAD_REQUEST)

    # Las cookies, como con Google (ADR-056)
    set_auth_cookie(response, sesion.access_token)
    set_refresh_token_cookie(response, sesion.refresh_token)
    set_csrf_cookie(response, sesion.csrf_token)
    pon_la_cookie_de_dispositivo(response, sesion.device_id, request)
    return sesion


@router.post(
    "/apple",
    response_model=AppleLoginResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Entrar o darse de alta con Apple (ticket)",
    description=(
        "Con el ticket de la vuelta y el nonce en claro que se guardó al empezar. Público. "
        "Pone las cookies de sesión como /auth/google. `name_missing`: a completar el perfil."
    ),
    tags=["Authentication"],
    responses=_RESPUESTAS_DEL_LOGIN,
)
@limiter.limit(APPLE_LOGIN_LIMIT, key_func=get_client_identifier)
async def apple_login(
    request: Request,
    response: Response,
    datos: AppleTicketLoginRequestDTO,
    use_case: AppleLoginUseCase = Depends(get_apple_login_use_case),
):
    """Entrar con Apple desde la web, la PWA o la app de Android."""
    return await _entra(request, response, datos, use_case)


@router.post(
    "/apple/native",
    response_model=AppleLoginResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Entrar o darse de alta con Apple (hoja nativa de iOS)",
    description=(
        "Con el authorizationCode de la hoja nativa, el nonce en claro y, la primera vez, "
        "el nombre. Público. Como POST /auth/apple."
    ),
    tags=["Authentication"],
    responses=_RESPUESTAS_DEL_LOGIN,
)
@limiter.limit(APPLE_LOGIN_LIMIT, key_func=get_client_identifier)
async def apple_native_login(
    request: Request,
    response: Response,
    datos: AppleNativeLoginRequestDTO,
    use_case: AppleLoginUseCase = Depends(get_apple_login_use_case),
):
    """Entrar con Apple desde la app de iOS."""
    return await _entra(request, response, datos, use_case)


# Del más concreto al más general: el primero que encaja
_ERRORES_DEL_VINCULO: tuple[tuple[type[ValueError], str, int], ...] = (
    (AppleLinkNeedsVerifiedEmailError, APPLE_LINK_NEEDS_VERIFIED_EMAIL, status.HTTP_403_FORBIDDEN),
    (
        AppleAlreadyLinkedToAnotherAccountError,
        APPLE_ALREADY_LINKED_TO_ANOTHER_ACCOUNT,
        status.HTTP_409_CONFLICT,
    ),
    (AppleAlreadyLinkedError, APPLE_ALREADY_LINKED, status.HTTP_409_CONFLICT),
    (AppleEmailMissingError, APPLE_EMAIL_MISSING, status.HTTP_400_BAD_REQUEST),
)


def _error_del_vinculo(error: ValueError) -> tuple[str, int]:
    """Su código y estado; cualquier otro (ticket, código, id_token), APPLE_AUTH_FAILED."""
    for tipo, codigo, estado in _ERRORES_DEL_VINCULO:
        if isinstance(error, tipo):
            return codigo, estado
    return APPLE_AUTH_FAILED, status.HTTP_400_BAD_REQUEST


async def _vincula(
    request: Request,
    response: Response,
    datos: AppleTicketRequestDTO | AppleNativeRequestDTO,
    user_id: str,
    use_case: LinkAppleAccountUseCase,
) -> LinkAppleAccountResponseDTO | JSONResponse:
    """Lo común de vincular con ticket o desde la hoja nativa."""
    # Todas las que traiga: durante el cambio de ruta pueden llegar dos (ADR-060)
    marcas = reautenticacion.marcas_de(request)
    _con_la_peticion(datos, request)
    try:
        # Gastada al empezar, de una vez, como con Google
        reautenticado = reautenticacion.gasta_la_que_valga(marcas, user_id)
        vinculado = await use_case.execute(datos, user_id, reautenticado=reautenticado)
    except ReauthenticationRequiredError:
        return respuesta_con_codigo(
            status.HTTP_403_FORBIDDEN, TEXTOS_DE_LA_REAUTENTICACION, REAUTHENTICATION_REQUIRED
        )
    except ValueError as error:
        return _error(*_error_del_vinculo(error))
    reautenticacion.borra_la_cookie(response)
    return vinculado


@router.post(
    "/apple/link",
    response_model=LinkAppleAccountResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Vincular Apple (ticket)",
    description="Vincula Apple a la cuenta con sesión, con el ticket de la vuelta y su nonce.",
    tags=["Authentication"],
    responses=_RESPUESTAS_DEL_VINCULO,
)
@limiter.limit(APPLE_LINK_LIMIT)  # por usuario
async def link_apple_account(
    request: Request,
    response: Response,
    datos: AppleTicketRequestDTO,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: LinkAppleAccountUseCase = Depends(get_link_apple_account_use_case),
):
    """Vincula Apple desde la web, la PWA o la app de Android."""
    return await _vincula(request, response, datos, str(current_user.id), use_case)


@router.post(
    "/apple/native/link",
    response_model=LinkAppleAccountResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Vincular Apple (hoja nativa de iOS)",
    description="Como /apple/link, con el authorizationCode de la hoja nativa y su nonce.",
    tags=["Authentication"],
    responses=_RESPUESTAS_DEL_VINCULO,
)
@limiter.limit(APPLE_LINK_LIMIT)  # por usuario
async def link_apple_account_native(
    request: Request,
    response: Response,
    datos: AppleNativeRequestDTO,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: LinkAppleAccountUseCase = Depends(get_link_apple_account_use_case),
):
    """Vincula Apple desde la app de iOS."""
    return await _vincula(request, response, datos, str(current_user.id), use_case)


@router.delete(
    "/apple/unlink",
    response_model=UnlinkAppleAccountResponseDTO,
    status_code=status.HTTP_200_OK,
    summary="Desvincular Apple",
    description=(
        "Desvincula Apple (con la marca de /auth/reauthenticate: la contraseña o, sin ella, "
        "el código del correo), si queda "
        "otra forma de entrar, y revoca sus tokens en Apple. Si Apple falla, quedan en la "
        "cola y se reintentan, cada vez más espaciado (unos 20 intentos, algo más de una "
        "semana)."
    ),
    tags=["Authentication"],
    responses={
        400: {"description": "`error_code` APPLE_NOT_LINKED"},
        403: {
            "description": (
                "`error_code` REAUTHENTICATION_REQUIRED (sin la marca, o ya usada o "
                "caducada); o el CSRF"
            )
        },
        404: {"description": "Apple no está configurado"},
        409: {"description": "`error_code` APPLE_ONLY_SIGN_IN_METHOD: no hay otra forma de entrar"},
        429: {"description": "Demasiados intentos de este usuario (10 por hora)"},
    },
)
@limiter.limit(APPLE_UNLINK_LIMIT)  # por usuario
async def unlink_apple_account(
    request: Request,
    response: Response,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: UnlinkAppleAccountUseCase = Depends(get_unlink_apple_account_use_case),
):
    """Desvincula Apple de la cuenta con sesión."""
    user_id = str(current_user.id)
    # Todas las que traiga: durante el cambio de ruta pueden llegar dos (ADR-060)
    marcas = reautenticacion.marcas_de(request)
    try:
        reautenticado = reautenticacion.gasta_la_que_valga(marcas, user_id)
        desvinculado = await use_case.execute(
            UnlinkAppleAccountRequestDTO(
                user_id=user_id,
                ip_address=get_trusted_client_ip(
                    request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
                ),
                user_agent=get_user_agent(request),
            ),
            reautenticado=reautenticado,
        )
    except ReauthenticationRequiredError:
        return respuesta_con_codigo(
            status.HTTP_403_FORBIDDEN, TEXTOS_DE_LA_REAUTENTICACION, REAUTHENTICATION_REQUIRED
        )
    except AppleOnlySignInMethodError:
        return _error(APPLE_ONLY_SIGN_IN_METHOD, status.HTTP_409_CONFLICT)
    except ValueError:
        # Sin Apple vinculado (o la cuenta ya no está): lo mismo
        return _error(APPLE_NOT_LINKED, status.HTTP_400_BAD_REQUEST)
    reautenticacion.borra_la_cookie(response)
    return desvinculado
