"""
Los avisos de servidor a servidor de Apple (ADR-062): POST /auth/apple/notifications.

Apple los manda (JSON `{"payload": "<JWT firmado por Apple>"}`) cuando un usuario
desactiva o activa el reenvío de su correo de reenvío, retira el permiso a la app o borra
su Apple ID. Sin sesión ni CSRF nuestros: vale la firma de Apple. Límite por red; el
cuerpo, con su tope (8 KB el campo; 256 KB todo, el tope general).

- 200 `{"status": "ok"}` con cualquier aviso válido, haya hecho algo o no (un `sub` que
  no conocemos también): Apple no tiene que reintentar, y nadie aprende qué `sub` existe.
- 400 `APPLE_NOTIFICATION_INVALID` con una firma o unas claims que no valen.
- 503 `APPLE_NOTIFICATION_UNAVAILABLE` si ahora no se puede comprobar (las claves de Apple
  no se pudieron pedir, o el `kid` no está y aún no se pueden volver a pedir): pasajero,
  Apple lo reenvía.
- 404 con Apple apagado, como el resto de sus rutas.

La URL que se da de alta en el portal de Apple, tras la release:
https://api.comebackgolf.com/api/v1/auth/apple/notifications
"""

from fastapi import APIRouter, Depends, Request, status
from fastapi.responses import JSONResponse

from src.config.dependencies import get_handle_apple_notification_use_case
from src.config.rate_limit import APPLE_NOTIFICATIONS_LIMIT, get_client_identifier, limiter
from src.config.settings import settings
from src.modules.user.application.dto.apple_dto import (
    AppleNotificationBodyDTO,
    HandleAppleNotificationRequestDTO,
)
from src.modules.user.application.ports.notificaciones_de_apple_port import (
    AvisoDeAppleInvalidoError,
    AvisoDeAppleNoComprobableError,
)
from src.modules.user.application.use_cases.handle_apple_notification_use_case import (
    HandleAppleNotificationUseCase,
)
from src.modules.user.infrastructure.api.v1.apple_activado import apple_activado
from src.shared.infrastructure.api.respuesta_con_codigo import respuesta_con_codigo
from src.shared.infrastructure.http.http_context_validator import (
    get_trusted_client_ip,
    get_user_agent,
)

APPLE_NOTIFICATION_INVALID = "APPLE_NOTIFICATION_INVALID"
APPLE_NOTIFICATION_UNAVAILABLE = "APPLE_NOTIFICATION_UNAVAILABLE"
_TEXTOS = {
    APPLE_NOTIFICATION_INVALID: "Invalid Apple notification.",
    APPLE_NOTIFICATION_UNAVAILABLE: "The notification cannot be checked now. Try again later.",
}
_RECIBIDO = {"status": "ok"}

router = APIRouter(dependencies=[Depends(apple_activado)])


@router.post(
    "/apple/notifications",
    status_code=status.HTTP_200_OK,
    summary="Avisos de servidor a servidor de Apple",
    description=(
        "Los manda Apple: `email-disabled`, `email-enabled`, `consent-revoked` y "
        "`account-delete` en un JWT firmado por Apple (ADR-062). Sin sesión ni CSRF. Retirar "
        "el permiso quita ese vínculo de Apple, cierra las sesiones de la cuenta y le avisa "
        "por correo; la cuenta sigue. Borrar el Apple ID hace lo mismo, salvo si Apple era su "
        "única forma de entrar: entonces la cuenta se borra como cuando la borra su dueño o, "
        "si algo en juego la retiene, queda pendiente y se borra sola cuando nada la retenga. "
        "El reenvío del correo se apunta. Idempotente."
    ),
    tags=["Authentication"],
    responses={
        200: {
            "description": "Recibido (también si el `sub` no tiene vínculo)",
            "content": {"application/json": {"example": _RECIBIDO}},
        },
        400: {"description": "`error_code` APPLE_NOTIFICATION_INVALID: firma o claims malas"},
        404: {"description": "Apple no está configurado"},
        413: {"description": "Cuerpo demasiado grande"},
        429: {"description": "Demasiados avisos desde esta red"},
        503: {
            "description": "`error_code` APPLE_NOTIFICATION_UNAVAILABLE: ahora no se puede "
            "comprobar (las claves de Apple); pasajero, Apple lo reenvía"
        },
    },
)
@limiter.limit(APPLE_NOTIFICATIONS_LIMIT, key_func=get_client_identifier)
async def apple_notifications(
    request: Request,
    datos: AppleNotificationBodyDTO,
    use_case: HandleAppleNotificationUseCase = Depends(get_handle_apple_notification_use_case),
) -> JSONResponse:
    """Atiende un aviso de Apple."""
    try:
        await use_case.execute(
            HandleAppleNotificationRequestDTO(
                payload=datos.payload,
                ip_address=get_trusted_client_ip(
                    request, settings.TRUSTED_PROXIES, settings.TRUST_CLOUDFLARE_HEADERS
                ),
                user_agent=get_user_agent(request),
            )
        )
    except AvisoDeAppleInvalidoError:
        return respuesta_con_codigo(
            status.HTTP_400_BAD_REQUEST, _TEXTOS, APPLE_NOTIFICATION_INVALID
        )
    except AvisoDeAppleNoComprobableError:
        return respuesta_con_codigo(
            status.HTTP_503_SERVICE_UNAVAILABLE, _TEXTOS, APPLE_NOTIFICATION_UNAVAILABLE
        )
    return JSONResponse(status_code=status.HTTP_200_OK, content=_RECIBIDO)
