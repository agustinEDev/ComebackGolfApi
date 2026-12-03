"""
El token de avisos del dispositivo de la sesión (ADR-063).

- PUT /api/v1/users/me/push-token: la app manda el token que le dio Apple o Google.
- DELETE /api/v1/users/me/push-token: deja de recibir avisos en este dispositivo.

El dispositivo es SIEMPRE el de la sesión (el `did` del token de acceso, que ya comprobó
`get_current_user`), nunca uno del cuerpo ni la cookie del dispositivo. Con los avisos
apagados (sin APNs ni FCM) las dos responden 404, como si no existieran.

El token nunca se escribe en un log ni vuelve en una respuesta: ni en la de éxito (204),
ni en un 422, que FastAPI rellenaría con lo recibido (`input`). Por eso el cuerpo se
valida aquí y sus errores salen sin lo que llegó.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import ValidationError

from src.config.dependencies import (
    get_current_user,
    get_delete_push_token_use_case,
    get_register_push_token_use_case,
)
from src.config.rate_limit import limiter
from src.config.settings import settings
from src.modules.user.application.dto.push_token_dto import (
    DeletePushTokenRequestDTO,
    PushTokenBodyDTO,
    RegisterPushTokenRequestDTO,
)
from src.modules.user.application.dto.user_dto import UserResponseDTO
from src.modules.user.application.exceptions import (
    PushDeviceNotFoundError,
    PushPlatformUnavailableError,
)
from src.modules.user.application.use_cases.delete_push_token_use_case import (
    DeletePushTokenUseCase,
)
from src.modules.user.application.use_cases.register_push_token_use_case import (
    RegisterPushTokenUseCase,
)
from src.modules.user.domain.value_objects.push_token import PushTokenInvalidoError
from src.shared.infrastructure.http.http_context_validator import (
    get_trusted_client_ip,
    get_user_agent,
)


def push_activado() -> None:
    """
    Raises:
        HTTPException: 404 con los avisos apagados (sin APNs ni FCM)
    """
    if not settings.PUSH.activado:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


router = APIRouter(dependencies=[Depends(push_activado)])


def sesion_que_ya_no_vale() -> HTTPException:
    """
    El 401 de una sesión que ya no vale, NUEVO cada vez: una excepción de módulo que se
    relanza va acumulando trazas y retiene los marcos de cada petición (con el token).
    """
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Dispositivo revocado. Por favor, inicia sesión nuevamente.",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _dispositivo_de_la_sesion(request: Request) -> str:
    """El dispositivo que comprobó `get_current_user`; sin él, la sesión no vale."""
    dispositivo = getattr(request.state, "dispositivo_actual", None)
    if not dispositivo:
        raise sesion_que_ya_no_vale()
    return str(dispositivo)


async def _cuerpo(request: Request) -> PushTokenBodyDTO:
    """El cuerpo validado; sus errores, sin lo que llegó (podría ser el token)."""
    try:
        return PushTokenBodyDTO.model_validate(await request.json())
    except ValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=error.errors(include_url=False, include_context=False, include_input=False),
        ) from None
    except (ValueError, RecursionError):
        # JSON mal formado (`JSONDecodeError` y `UnicodeDecodeError` son ValueError) o
        # anidado hasta reventar la pila del analizador: un 422, nunca un 500
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The body must be JSON.",
        ) from None


@router.put(
    "/users/me/push-token",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Register this device's push token",
    description=(
        "Stores the APNs (iOS) or FCM (Android) token for the device of the current "
        "session, replacing the one it had. A token already stored for another device or "
        "account moves to this one. The token is never returned. 404 while push "
        "notifications are not configured."
    ),
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"application/json": {"schema": PushTokenBodyDTO.model_json_schema()}},
        }
    },
)
@limiter.limit("20/minute")
async def register_my_push_token(
    request: Request,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: RegisterPushTokenUseCase = Depends(get_register_push_token_use_case),
) -> None:
    dispositivo = _dispositivo_de_la_sesion(request)
    cuerpo = await _cuerpo(request)
    try:
        await use_case.execute(
            RegisterPushTokenRequestDTO(
                user_id=str(current_user.id),
                device_id=dispositivo,
                access_issued_at=getattr(request.state, "emision_del_acceso", None),
                ip_address=get_trusted_client_ip(request),
                user_agent=get_user_agent(request),
                platform=cuerpo.platform,
                token=cuerpo.token,
                apns_environment=cuerpo.apns_environment,
            )
        )
    except PushTokenInvalidoError:
        # En inglés, como el resto de los errores; nunca con el token
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Invalid push token, platform or APNs environment.",
        ) from None
    except PushPlatformUnavailableError:
        # 422 y no 404: la ruta existe (hay avisos), pero no para esa plataforma
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Push notifications are not available for this platform.",
        ) from None
    except PushDeviceNotFoundError:
        raise sesion_que_ya_no_vale() from None


@router.delete(
    "/users/me/push-token",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Stop push notifications on this device",
    description=(
        "Removes the push token of the current session's device. 204 also when it had "
        "none. 404 while push notifications are not configured."
    ),
)
@limiter.limit("20/minute")
async def delete_my_push_token(
    request: Request,
    current_user: UserResponseDTO = Depends(get_current_user),
    use_case: DeletePushTokenUseCase = Depends(get_delete_push_token_use_case),
) -> None:
    await use_case.execute(
        DeletePushTokenRequestDTO(
            user_id=str(current_user.id), device_id=_dispositivo_de_la_sesion(request)
        )
    )
